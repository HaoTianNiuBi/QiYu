"""User-confirmed calendar blocks. All times are local wall times in China."""

from datetime import date, datetime, time, timedelta, timezone
import uuid

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field

import agenda_drafts


SCHEMA = """
CREATE TABLE IF NOT EXISTS agenda_items(
    owner TEXT NOT NULL, bid TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL,
    start TEXT NOT NULL, end TEXT NOT NULL, deadline TEXT,
    done INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(owner,bid,id)
);
CREATE INDEX IF NOT EXISTS agenda_start ON agenda_items(owner,bid,start);
"""
CHINA = timezone(timedelta(hours=8))


class Input(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=80)
    version: int = Field(default=0, ge=0)
    title: str = Field(min_length=1, max_length=100)
    duration: int = Field(ge=1, le=1440, strict=True)
    start: str | None = Field(default=None, max_length=16)
    # A deadline means this is a flexible task, otherwise the start is fixed.
    deadline: str | None = Field(default=None, max_length=16)
    firstDay: date | None = None
    availableFrom: str = Field(default='08:00', max_length=5)
    availableUntil: str = Field(default='22:00', max_length=5)
    source: agenda_drafts.Source | None = None
    assistantVersion: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')


class Completion(BaseModel):
    version: int = Field(ge=1)
    done: bool


def _now():
    return datetime.now(CHINA).replace(tzinfo=None)


def _fmt(stamp):
    return stamp.isoformat(timespec='minutes')


def _parse(value):
    try:
        stamp = datetime.fromisoformat(value or '')
        if stamp.tzinfo or _fmt(stamp) != value or not 1900 <= stamp.year < 9999:
            raise ValueError
        return stamp
    except ValueError:
        raise HTTPException(422, '请填写有效的日期和时间') from None


def _item(row):
    return {key: row[key] for key in ('id', 'title', 'start', 'end', 'deadline', 'version')} | {'done': bool(row['done'])}


def list_items(c, who, bid, start=None, end=None):
    sql = 'SELECT * FROM agenda_items WHERE owner=? AND bid=?'
    args = [who, bid]
    if start:
        sql += ' AND start>=?'
        args.append(start)
    if end:
        sql += ' AND start<?'
        args.append(end)
    return [_item(row) for row in c.execute(sql + ' ORDER BY start', args)]


def _lookup(c, who, bid, identifier, version):
    if identifier is None and version == 0:
        return
    row = c.execute('SELECT version FROM agenda_items WHERE owner=? AND bid=? AND id=?',
                    (who, bid, identifier)).fetchone()
    if row is None:
        raise HTTPException(404, '此安排已不存在，请刷新日程')
    if row['version'] != version:
        raise HTTPException(409, '此安排已变动，请刷新日程后再操作')


def _limits(body, now):
    deadline = _parse(body.deadline)
    if deadline <= now:
        raise HTTPException(422, '截止时间已过，请换一个时间')
    day = max(body.firstDay or now.date(), now.date())
    if day > deadline.date():
        raise HTTPException(422, '最早安排日期不能晚于截止日期')
    if deadline.date() - day > timedelta(days=366):
        raise HTTPException(422, '请缩短安排范围，最多可查找一年的空档')
    try:
        first, last = (time.fromisoformat(t) for t in (body.availableFrom, body.availableUntil))
        if first.strftime('%H:%M') != body.availableFrom or last.strftime('%H:%M') != body.availableUntil:
            raise ValueError
    except ValueError:
        raise HTTPException(422, '请填写有效的可用时段') from None
    if last <= first:
        raise HTTPException(422, '每天的结束时间需晚于开始时间')
    return day, first, last, deadline


def _check_form(c, who, bid, body):
    if not body.title.strip():
        raise HTTPException(422, '给这项安排起个名字')
    _lookup(c, who, bid, body.id, body.version)


def suggest(c, who, bid, body, now):
    """Offer the earliest fit in each free block. A suggestion never writes data."""
    _check_form(c, who, bid, body)
    day, first, last, deadline = _limits(body, now)
    length = timedelta(minutes=body.duration)
    busy = {}
    for item in list_items(c, who, bid, day.isoformat(), body.deadline):
        if item['id'] != body.id:
            begin = _parse(item['start'])
            busy.setdefault(begin.date(), []).append((begin, _parse(item['end'])))
    slots, alternatives = [], []
    # Prefer five-minute boundaries today, but keep a tighter fit before the deadline.
    earliest = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    soon = now.replace(second=0, microsecond=0) + timedelta(minutes=5 - now.minute % 5)
    while day <= deadline.date() and len(slots) < 3:
        cursor = max(datetime.combine(day, first), earliest)
        stop = min(datetime.combine(day, last), deadline)
        for begin, end in [*busy.get(day, ()), (stop, stop)]:
            limit = min(begin, stop)
            if cursor + length <= limit:
                if cursor < soon and soon + length <= limit:
                    cursor = soon
                slots.append({'start': _fmt(cursor), 'end': _fmt(cursor + length)})
                if len(slots) == 3:
                    break
                # On an otherwise empty day offer a choice beyond early morning.
                for anchor in (time(13, 30), time(18, 30)):
                    other = datetime.combine(day, anchor)
                    if cursor + length <= other and other + length <= limit:
                        alternatives.append({'start': _fmt(other), 'end': _fmt(other + length)})
            cursor = max(cursor, end)
            if cursor >= stop:
                break
        day += timedelta(days=1)
    return sorted((slots + alternatives)[:3], key=lambda slot: slot['start'])


def save(c, who, bid, body, now):
    _check_form(c, who, bid, body)
    start = _parse(body.start)
    end = start + timedelta(minutes=body.duration)
    if end.date() != start.date():
        raise HTTPException(422, '请将跨天的任务拆成两次安排')
    if body.deadline is not None:
        day, first, last, deadline = _limits(body, now)
        if (start < now or start.date() < day or end > deadline
                or start.time() < first or end.time() > last):
            raise HTTPException(409, '时段已过或超出可用范围，请重新查找空档')
    # The caller holds BEGIN IMMEDIATE: validate again inside the insert transaction.
    taken = c.execute('''SELECT start,end FROM agenda_items WHERE owner=? AND bid=? AND id!=?
                         AND start<? AND end>? ORDER BY start LIMIT 1''',
                      (who, bid, body.id or '', _fmt(end), body.start)).fetchone()
    if taken:
        raise HTTPException(409, f"与 {taken['start'][11:]}–{taken['end'][11:]} 的日程重叠，请换个时间")
    fields = (body.title.strip(), body.start, _fmt(end), body.deadline)
    identifier = body.id or uuid.uuid4().hex
    if body.id:
        c.execute('''UPDATE agenda_items SET title=?,start=?,end=?,deadline=?,version=version+1
                     WHERE owner=? AND bid=? AND id=?''', (*fields, who, bid, identifier))
    else:
        c.execute('''INSERT INTO agenda_items(owner,bid,id,title,start,end,deadline)
                     VALUES (?,?,?,?,?,?,?)''', (who, bid, identifier, *fields))
    return _item(c.execute('SELECT * FROM agenda_items WHERE owner=? AND bid=? AND id=?',
                           (who, bid, identifier)).fetchone())


def register(app, planning_scope, data_control, allowed, assistant_state):
    path = '/api/planning/{bid}/agenda'

    @app.get(path)
    def week(bid: str, request: Request, response: Response, week: date):
        response.headers['Cache-Control'] = 'private, no-store'
        if not 1900 <= week.year < 9999:
            raise HTTPException(422, '日期超出范围')
        with planning_scope(request, bid) as (c, who):
            return list_items(c, who, bid, week.isoformat(), (week + timedelta(days=7)).isoformat())

    @app.post(path + '/drafts')
    def drafts(bid: str, request: Request, response: Response, body: agenda_drafts.Source):
        response.headers['Cache-Control'] = 'private, no-store'
        with planning_scope(request, bid) as (c, who):
            return agenda_drafts.drafts(c, who, bid, body, _now(), allowed)

    @app.post(path + '/preview')
    def preview(bid: str, request: Request, body: Input):
        with planning_scope(request, bid) as (c, who):
            now = _now()
            agenda_drafts.recheck(c, who, bid, body.source, now, allowed)
            return suggest(c, who, bid, body, now)

    @app.put(path)
    def upsert(bid: str, request: Request, body: Input):
        with planning_scope(request, bid) as (c, who):
            data_control.require_workspace(c, who)
            now = _now()
            agenda_drafts.recheck(c, who, bid, body.source, now, allowed)
            if body.assistantVersion:
                if assistant_state(c, who, bid)[0] != body.assistantVersion or _parse(body.start) < now:
                    raise HTTPException(409, '空档或依据已变化，请重新查找。')
            item = save(c, who, bid, body, now)
            data_control.advance(c, who)
            return item

    @app.patch(path + '/{identifier}')
    def complete(bid: str, identifier: str, request: Request, body: Completion):
        with planning_scope(request, bid) as (c, who):
            data_control.require_workspace(c, who)
            _lookup(c, who, bid, identifier, body.version)
            c.execute('UPDATE agenda_items SET done=?, version=version+1 WHERE owner=? AND bid=? AND id=?',
                      (body.done, who, bid, identifier))
            data_control.advance(c, who)
            return {'ok': True}

    @app.delete(path + '/{identifier}')
    def remove(bid: str, identifier: str, request: Request, version: int):
        with planning_scope(request, bid) as (c, who):
            data_control.require_workspace(c, who)
            _lookup(c, who, bid, identifier, version)
            c.execute('DELETE FROM agenda_items WHERE owner=? AND bid=? AND id=?', (who, bid, identifier))
            data_control.advance(c, who)
            return {'ok': True}
