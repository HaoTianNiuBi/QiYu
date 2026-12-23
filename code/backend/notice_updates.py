"""Reconcile dated clauses within a single authorized set of notices.

An upload time is not a publication date. Only explicit corrections can replace
a previous value. Unresolved contradictions stay visible, but cannot schedule.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
import re

import knowledge as k
import attachment_layout

_PHASE = re.compile(r'初赛|复赛|决赛|校赛|校内选拔|省赛|国赛|全国赛|预赛')
_GENERIC = {'报名', '比赛', '通知', '原文', '扫描件', '附件', '参赛', '竞赛资料', '资料'}


def identity(source):
    title = source['title']
    edition = tuple(sorted(set(k.EDITION.findall(k.DATE_TEXT.sub('', title)))))
    key = k._topic_key(title)
    if not key or key in _GENERIC or len(key) < 2:
        key = '#' + str(source.get('id', id(source)))
    return key, edition


@dataclass(frozen=True)
class Due:
    doc: str
    stage: str
    day: date
    clock: str
    phase: str
    revised: bool

    @property
    def value(self):
        return self.day, self.clock


@dataclass
class Resolution:
    entries: list[Due]
    conflicts: list[list[Due]]
    replaced: dict[Due, list[Due]]

    def blocked(self, identifier, stage, day, clock):
        for group in (*self.conflicts, *self.replaced.values()):
            for e in group:
                if e.doc == identifier and e.stage == stage and e.day.isoformat() == day and (
                        not clock or not e.clock or e.clock.strip() == clock.strip()):
                    return True
        return False


def entries(source):
    text = source['quote']
    changed = set()
    phases = {}
    # Only annotate the dated clause, not unrelated dates in a correction.
    for line in k.normalize_ocr(text).splitlines():
        for clause in k._deadline_clauses(k.normalize_deadline_changes(line)):
            if not k.DEADLINE_DATE.search(clause):
                continue
            phase = _PHASE.search(clause) or _PHASE.search(source['title'])
            for key in k._deadline_entries(clause):
                if phase:
                    phases[key] = phase[0]
                if k.DEADLINE_REVISION.search(clause) and not re.search(r'不(?:再)?(?:作)?(?:延|调|变)|维持原定', clause):
                    changed.add(key)
    explicit = re.search(r'更正|勘误|延期|修订|改期|调整|变更', source['title']) and not changed
    for key in dict.fromkeys(k._deadline_entries(text)):
        yield Due(source['id'], *key, phases.get(key, ''), bool(key in changed or explicit))


def resolve(sources):
    grouped = defaultdict(list)
    for source in sources:
        scope = identity(source)
        for event in entries(source):
            grouped[scope, event.phase, event.stage].append(event)
    result = Resolution([], [], {})
    for events in grouped.values():
        different = len({event.value for event in events}) > 1
        if not different or len({event.doc for event in events}) == 1:
            result.entries.extend(events)
            continue
        updates = [event for event in events if event.revised]
        if updates and len({event.value for event in updates}) == 1:
            winner = updates[0]
            result.entries.append(winner)
            result.replaced[winner] = [item for item in events if item.value != winner.value]
        else:
            result.conflicts.append(events)
    return result


def authorized(c, who, bid, permitted):
    """Never use a hidden title or line to suppress a visible deadline."""
    sources = []
    rows = c.execute("""SELECT id,title,filename,version,text FROM knowledge_files
        WHERE owner=? AND bid=? AND status='ready' AND kind='notice' ORDER BY updated DESC,id""", (who, bid))
    for row in rows:
        if not all(k.file_line_allowed(s, permitted) for s in (row['title'], row['filename'])):
            continue
        lines = (s for s in k.normalize_ocr(row['text']).splitlines() if s.strip())
        text = '\n'.join(s if (k.END_MARKER.search(s) or k.DEADLINE_DATE.search(s))
                         and k.file_line_allowed(s, permitted) else '…' for s in lines)
        sources.append({key: row[key] for key in ('id', 'title', 'filename', 'version')} | {'quote': text})
    return sources


def answer(query, evidence, today):
    sources = k._deadline_sources(query, evidence)
    if not sources:
        return None
    fields = k._requested_stages(query)
    # Older, unpersisted OCR excerpts have no file ID. Resolve on private keys
    # without mutating those excerpts or returning synthetic IDs as citations.
    by_id = {s.get('id', ('legacy', i)): s for i, s in enumerate(sources)}
    result = resolve([dict(source, id=key) for key, source in by_id.items()])
    used, lines = {}, []
    phases = set(_PHASE.findall(query))

    def requested(event):
        return (not fields or event.stage in fields) and (not phases or not event.phase or event.phase in phases)

    def cite(event):
        used[event.doc] = by_id[event.doc]
        title = f'《{used[event.doc]["title"]}》'
        for line in used[event.doc]['quote'].splitlines():
            name = attachment_layout.row_name(line)
            if name and (event.stage, event.day, event.clock) in k._deadline_entries(line):
                return title + name + ' · '
        return title

    for event in result.entries:
        if not requested(event):
            continue
        days = (event.day - today).days
        remaining = f'还有 {days} 天' if days > 0 else ('截止日期是今天' if days == 0 else f'截止日期已过 {-days} 天')
        label = '截止日期' if event.stage == '截止' else event.stage + '截止'
        changed = '已更正为' if event in result.replaced else '：'
        lines.append(f'- {cite(event)}{event.phase}{label}{changed}{event.day:%Y年%m月%d日}{event.clock}，{remaining}。')
        for old in result.replaced.get(event, []):
            cite(old)
    for group in result.conflicts:
        event = group[0]
        if requested(event):
            values = '，'.join(f'{cite(item)} {item.day:%Y年%m月%d日}{item.clock}' for item in group)
            lines.append(f'- {event.phase}{event.stage}时间冲突，待核实。{values}。请以主办方最新通知为准。')
    if not lines:
        return None
    return {'text': '\n'.join([f'按 {today:%Y年%m月%d日} 计算，资料里写明的日期如下。', *lines]),
            'knowledgeSources': list(used.values())}
