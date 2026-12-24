"""A read-only contest assistant. No job, prompt, plan or calendar writes."""
from contextlib import contextmanager
import hashlib
import hmac
import json
import re
import secrets

from fastapi import HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

import agenda
import contest_review as review
import contest_tools
import contest_time
import evidence_checks
import knowledge
import knowledge_web
import memory_policy
import notice_updates
import opportunity_records

_SESSION_KEY = secrets.token_bytes(32)
_STALE = '资料、权限或日程有变化，请重新核对。'
_SCHEDULE = re.compile('空档|空闲|有空|排程|安排.{0,8}(时间|小时|分钟|准备|日程)|日程|找时间|(?:找|留|腾|排|挤|抽).{0,12}(分钟|刻钟|小时)')
_QUALIFY = re.compile('资格|报名条件|要求|适合|推荐|条件|符合|能否|能不能|可以报|能报|可报|能参加|参加什么|哪些|参赛|核对|核实|报名吗')
_CERT = re.compile('证书|获奖|奖项|奖状|[四六]级|计算机[一二三四]级|普通话[一二三]级|CET[ -]?[46]', re.I)
_ONLY_PUBLIC = re.compile(
    r'(?:仅|只)(?:查|看|用|搜|访问|从|根据|参考)(?:一?下|询|索)?(?:学校|我校|本校|校内)?(?:官网|学校网站|公开|网络|网上)|'
    r'(?:不要|别|不|无需|不用|不需要)(?:再|去)?(?:查|用|看|参考|读取|使用|搜索)(?:询)?(?:我的|个人|本地|上传的|我上传的)(?:资料|数据|记忆|知识库|信息|原件)')
_OFFLINE = re.compile(r'离线|只在本地|仅在本机|不要(?:外发|调用模型)|不.{0,3}发给.{0,5}(?:模型|DeepSeek)|'
                      r'(?:不要|别|不|无需|不用|禁止|不允许|不需要|不想)(?:再|去|使用)?(?:联网|上网|调用AI|用AI|用模型|用大模型|用DeepSeek)', re.I)
_CAMPUS = re.compile('学校|官网|最新|校内|校园|联网|近期|公告|竞赛|比赛|报名|赛项|杯')
_NO_AWARD = re.compile(r'(?<!能)(?:不要|别|不|无需|不用|不需要)(?:再|去)?(?:查|看|用|读|参考|检索|使用|读取)?'
                       r'(?:询)?(?:我上传的|我的|个人|任何|已有|本地)?(?:证书|获奖|奖状|四级|六级)')
_NO_AGENDA = re.compile(r'(?<!能)(?:不要|别|不|无需|不用|不需要)(?:再|去)?(?:查|看|用|查看|使用|访问|打开|调取|排|找|安排|读取|参考|排查|结合|根据)?'
                        r'(?:询)?(?:我的|本周|明天|任何|已有|当前|本库|个人|今天|的){0,3}(?:空档|日程|日历|课表|找时间|安排时间)')


_LOOK_FOR_TIME = re.compile(
    r'空[档闲当]|空余时间|什么时候有空|(?:有空|有时间)(?:吗|么|开会|碰面|聚一聚)|哪.{0,7}(?:有空|能开会)|'
    r'(?:找|查|排|留|挤|腾|抽|约).{0,15}(?:分钟|刻钟|小时|时间段)|'
    r'(?:有哪|哪段|什么时间|什么时候|几点|有没有|能否|能不能|连续|连着).{0,12}(?:分钟|刻钟|小时).{0,10}(?:能|可以|开会|碰面|复习|用来|吗|[？?])|'
    r'(?:帮我|给我|请).{0,5}(?:找时间|排程|排.{0,3}日程|安排.{0,8}(?:时间|会议))')
_CONTEST = re.compile(r'比赛|竞赛|赛事|参赛|大赛|[\u3400-\u9fffA-Za-z0-9]{2,}杯|报名资格')
_PERSONAL_ENTRY = re.compile(r'能不能报|可不可以报|能否报|能报|可以报|报得了|能不能参加|能否参加|可以参加|能参赛|'
                             r'(?:我|我们|帮我|核对|核实).{0,12}(?:有资格|符合|参赛资格|报名条件|报名资格)')
_NO_TIME = re.compile(r'(?:别|无需|不要|不需要|不用|不必|禁止).{0,5}(?:日历|查日程|看日程|找空[闲档]|空闲时间|排程)')
_STORY = re.compile(r'假设|假如|如果|例如|比如|扮演|他说|她说|转述|[“”「」"]')


def wants_schedule(text):
    return bool((_SCHEDULE.search(text) or _LOOK_FOR_TIME.search(text))
                and not (_NO_AGENDA.search(text) or _NO_TIME.search(text)))


def chat_intent(text):
    """Only an actual request should route out of ordinary conversation."""
    if (_ONLY_PUBLIC.search(text) or memory_policy.declines_context(text) or len(text.strip()) > 500
            or re.search(r'提醒我|记得提醒|[别不]忘了提醒|什么是|怎么用|解释一下|[他她]说|翻译|写(?:个|一段|一篇)故事', text)):
        return False
    if wants_schedule(text) and _LOOK_FOR_TIME.search(text):
        return bool(re.search(r'请|帮我|给我|查|看一下|排|找|有没有|哪|多少|什么时候|几点|能不能|可以吗|腾|留|抽|挤|'
                              r'(?:有空|有时间|有空档|有空闲)(?:吗|么)|'
                              r'(?:分钟|小时|刻钟|空档|空当)(?:[？?]|.{0,8}(?:能|可以)(?:开会|碰面|安排))', text))
    return bool(_CONTEST.search(text) and _PERSONAL_ENTRY.search(text) and not _STORY.search(text))


def _title(text):
    # Carry the activity, never a full question, source excerpt or appointment title.
    event = re.search(r'([\u3400-\u9fffA-Za-z0-9]{2,10}杯)', text)
    prefix = re.split(r'我们|能不能|可以|参加|准备|报名|报|为了|核对|开会|那个|关于|我|查一下|能否|能', event[1])[-1] if event else ''
    if len(prefix) < 3:
        prefix = ''
    if re.search('开会|碰头|开个会|会议|组会|团队讨论', text):
        return (prefix + ' · ' if prefix else '') + '开会'
    if event or re.search('竞赛|参赛|比赛', text):
        return (prefix + ' · ' if prefix else '') + '准备参赛材料'
    activity = re.search(r'复习(?:英语|数学|高数|四级|六级)?|整理(?:资料|材料|笔记)|准备答辩|练习听力|写作业|写报告|自习|跑步|健身|练琴|画画', text)
    return activity[0] if activity else '预留时间'


class Question(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    question: str = Field(min_length=1, max_length=500)
    revision: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    online: bool = Field(default=False, strict=True)
    model: bool = Field(default=False, strict=True)
    year: int | None = Field(default=None, ge=1, le=5, strict=True)
    team: int | None = Field(default=None, ge=1, le=100, strict=True)


def _tools(body):
    q = body.question
    public = bool(_ONLY_PUBLIC.search(q) or memory_policy.declines_context(q))
    wants_online = bool(body.online and (public or _CAMPUS.search(q)) and not knowledge_web.declines_web(q))
    if public:
        return {'official'} if wants_online else set(), ['official'] if wants_online else []
    schedule = wants_schedule(q)
    if schedule and not (_CONTEST.search(q) or _CERT.search(q) or re.search(r'证书|报名|截止前|提交前|竞赛通知|查官网', q)):
        return {'schedule'}, ['schedule']
    qualify = bool(_QUALIFY.search(q) or _PERSONAL_ENTRY.search(q) or re.search('哪些比赛|参加.*赛|只看(?:线上|线下|周末|工作日)', q))
    awards = not _NO_AWARD.search(q)
    check = bool(_CERT.search(q)) and awards
    competition = bool(_CAMPUS.search(q) or qualify or re.search(r'材料|通知|复赛|提交|截止|活动|大赛', q))
    allowed = set()
    plan = []
    if competition or not (check or schedule):
        allowed.add('notices')
        plan.append('notices')
    if check or (qualify and awards):
        allowed.add('certificates')
        if check:
            plan.append('certificates')
    if wants_online:
        allowed.add('official')
        if re.search('官网|学校|最新|近期|联网|校内|校园|最近', q):
            plan.append('official')
    if qualify:
        allowed.add('eligibility')
        plan.append('eligibility')
    if schedule:
        allowed.add('schedule')
        plan.append('schedule')
    return allowed, plan


def _preferences(c, who, bid, permitted, day):
    result = {}
    for row in opportunity_records.records(c, who, bid):
        if not permitted(row['text']) or not opportunity_records.sources(c, who, bid, row['source']).fetchone():
            continue
        record = opportunity_records.present(row)
        if ((record['supersededFrom'] and record['supersededFrom'] <= day) or record['effectiveFrom'] > day
                or (record['effectiveUntil'] and record['effectiveUntil'] < day)):
            continue
        result[record['kind']] = record
    return list(result.values())


def _current_filters(text, records):
    """One-turn choices override stored filters without saving a new preference."""
    active = {p['kind']: p['value'] for p in records}
    options = {'线上': ('venue', 'online_only'), '线下': ('venue', 'onsite_only'),
               '周末': ('timing', 'weekend_only'), '工作日': ('timing', 'weekday_only')}
    for clause in re.split('[，,。；;！!？?\n]', text):
        if re.search('如果|假设|假如|不要|不只|不是|别只|不能|是否|能否|报名方式|线上报名|线下报名', clause):
            continue
        if re.search('不限形式|线上线下都|取消形式限制', clause):
            active.pop('venue', None)
        if re.search('不限时段|工作日周末都|取消时段限制', clause):
            active.pop('timing', None)
        for term, (kind, value) in options.items():
            if re.search(r'(?:只|仅)(?:能|看|想|考虑|筛选|参加|要|选){0,2}(?:参加|在)?' + term, clause):
                if sum(word in clause for word, (k, _) in options.items() if k == kind) == 1:
                    active[kind] = value
    return active


def profile_rows(records, safe):
    """Candidates must be stated by the user. An active record alone is not confirmation."""
    rows = []
    for item in records:
        if item['status'] != 'active' or item['kind'] != 'fact':
            continue
        content = item['content']
        source = item['sourceMessage']['text']
        if not safe(content) or not safe(source) or _STORY.search(source):
            continue
        year, team = evidence_checks.stated_profile(content)
        if year or team:
            rows.append({'id': item['id'], 'version': item['version'], 'year': year, 'team': team,
                         'context': source if item['version'] == 1 else content})
    return rows


def _suggested(rows, question, cards, confirmed):
    fields = {rule.get('field') for card in cards for rule in card['checks'] if rule['state'] == 'unknown'}
    suggestions, citations = {}, []
    if _STORY.search(question) or memory_policy.declines_context(question):
        return suggestions, citations
    for field in ('year', 'team'):
        if field not in fields or confirmed[field]:
            continue
        choices = {}
        for row in rows:
            if not row[field]:
                continue
            if field == 'team':
                # A team named for another cup is not this application's team.
                labels = re.findall(r'([\u3400-\u9fffA-Za-z0-9]{2}杯)', row['context'])
                if labels and not any(label in question or any(label in card['title'] for card in cards)
                                      for label in labels):
                    continue
            choices.setdefault(row[field], row['id'])
        if len(choices) == 1:
            value, mid = next(iter(choices.items()))
            suggestions[field] = value
            if mid not in citations:
                citations.append(mid)
    return suggestions, citations


def state(c, who, bid, permissions, safe, records):
    profiles = profile_rows(records, safe)
    version = _version(c, who, bid, permissions, safe, profiles)
    return version, safe, profiles


def _version(c, who, bid, permissions, safe, profiles):
    files = [tuple(row) for row in c.execute("""SELECT id, version, status, updated FROM knowledge_files
        WHERE owner=? AND bid=? ORDER BY id""", (who, bid))]
    times = [tuple(row) for row in c.execute("""SELECT id, version, start, end FROM agenda_items
        WHERE owner=? AND bid=? ORDER BY id""", (who, bid))]
    day = agenda._now().date().isoformat()
    parts = (who, bid, day, permissions, files, times, [(r['id'], r['version']) for r in profiles],
             knowledge.school(c, who, bid),
             _preferences(c, who, bid, safe, day))
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()
    return hmac.new(_SESSION_KEY, payload, hashlib.sha256).hexdigest()


def _find_slots(c, who, bid, text, notices, cards, now):
    duration = contest_time.duration(text)
    none = {'duration': duration, 'slots': []}

    def skip(reason):
        return {**none, 'note': reason}

    if not 1 <= duration <= 840:
        return skip('请指定 1 至 840 分钟内的时长。')
    try:
        first, end = contest_time.dates(text, now.date())
        start_hour, end_hour = contest_time.hours(text, duration)
    except ValueError as error:
        return skip(str(error))
    until = f'{end}T{end_hour}'
    if notices:
        # Do not quietly borrow another competition's date or invent a closing time.
        if len({notice_updates.identity(s) for s in notices}) > 1:
            return skip('请指明要准备的比赛。')
        if any(d['conflict'] for d in cards):
            return skip('公告时间冲突，暂不推荐时段。')
        if any(d['state'] == 'no' for d in cards):
            return skip('有未通过的条件，请先核对。')
        resolution = notice_updates.resolve(notices)
        stage = '作品提交' if re.search('作品|交件|交稿|提交|交材料', text) and '报名表' not in text else '报名'
        times = {e.value for e in resolution.entries if e.stage == stage}
        if any(x[0].stage == stage for x in resolution.conflicts) or len(times) > 1:
            return skip(f'{stage}有多个截止时间，请先核对。')
        if not times or not next(iter(times))[1]:
            return skip(f'{stage}截止日期或时刻不完整，请先核对。')
        day, clock = next(iter(times))
        until = min(until, f'{day}T{clock.strip()}')
    elif re.search('报名前|截止前|提交前|比赛前|竞赛|比赛|杯', text):
        return skip('未找到可核对的公告，请先补充资料。')
    body = agenda.Input(title='准备材料', duration=duration, firstDay=first, deadline=until,
                        availableFrom=start_hour, availableUntil=end_hour)
    try:
        slots = agenda.suggest(c, who, bid, body, now)
    except HTTPException as error:
        return skip(str(error.detail))
    return {**none, 'slots': slots, 'note': '' if slots else '这段时间没有足够长的空档。'}


class Run:
    """Open a short transaction per read. Never hold SQLite during network I/O."""

    def __init__(self, scope, request, bid, body, read_state):
        self.scope, self.request, self.bid, self.body = scope, request, bid, body
        self.read_state = read_state
        self.version = body.revision or ''
        self.profiles, self.citations = [], []
        self.model_allowed = body.model and not _OFFLINE.search(body.question)
        self.allowed, self.plan = _tools(body)
        year, team = evidence_checks.stated_profile(body.question)
        self.year, self.team = body.year or year, body.team or team
        self.executed = {}
        self.notices, self.awards, self.sites, self.cards = [], [], [], []
        self.prefs, self.slot = [], None
        self.web_note = ''
        self.model_note = '按要求仅在本机核对。' if body.model and not self.model_allowed else ''
        self.mode = 'local'

    @contextmanager
    def read(self):
        with self.scope(self.request, self.bid) as (c, who):
            stamp, safe, self.profiles = self.read_state(c, who, self.bid)
            if self.version and stamp != self.version:
                raise HTTPException(409, _STALE)
            self.version = stamp
            yield c, who, safe

    def prepare(self):
        with self.read() as (_, _, safe):
            if not safe(self.body.question):
                raise HTTPException(422, '请去掉隐私信息，只保留竞赛问题。')

    def public_query(self):
        return knowledge_web.personal_campus_query(self.body.question, True) or '学校官网 近期竞赛 报名 参赛资格 公告'

    def _invoke(self, name):
        with self.read() as (c, who, safe):
            if name in ('notices', 'certificates'):
                kind = 'notice' if name == 'notices' else 'award'
                items = review.documents(c, who, self.bid, kind, self.body.question, safe)
                if kind == 'notice':
                    self.notices = items
                else:
                    self.awards = items
                return len(items)
            if name == 'eligibility':
                self.cards = review.evaluate(self.notices, self.awards, self.sites, agenda._now(),
                                             self.year, self.team)
                self.prefs = _preferences(c, who, self.bid, safe, agenda._now().date().isoformat())
                return len(self.cards)
            if name == 'schedule':
                self.slot = _find_slots(c, who, self.bid, self.body.question, self.notices, self.cards, agenda._now())
                return len(self.slot['slots'])
            if name != 'official':
                raise HTTPException(422, '无法执行该操作。')
            school = knowledge.school(c, who, self.bid)
            if not (school['name'] or school['url']) or not safe(school['name']):
                self.web_note = '请先在资料页填写学校官网。'
                return 0
        # No user clauses, model arguments, grades, or extracts are part of a web query.
        self.sites, self.web_note = knowledge_web.official_lookup(
            self.public_query(), school_name=school['name'], school_url=school['url'])
        self.sites = review.official_results(self.sites, self.public_query(), agenda._now())
        if self.sites and not any(site['candidate'] for site in self.sites):
            self.web_note = '官网结果中没有可确认仍在报名的通知。'
        if not self.sites and not self.web_note:
            self.web_note = '没有找到相关官网公告。'
        return len(self.sites)

    def execute(self, name, origin):
        if name in self.executed or name not in self.allowed:
            return
        if name in ('eligibility', 'schedule'):
            yield from self.execute('notices', 'dependency')
        if name in ('eligibility', 'schedule') and 'official' in self.plan:
            yield from self.execute('official', 'dependency')
        if name == 'eligibility' and ('certificates' in self.plan or any(_CERT.search(s['quote']) for s in self.notices)):
            yield from self.execute('certificates', 'dependency')
        if name == 'schedule' and 'eligibility' in self.plan:
            yield from self.execute('eligibility', 'dependency')
        event = {'type': 'step', 'tool': name, 'origin': origin}
        yield {**event, 'state': 'running'}
        count = self._invoke(name)
        self.executed[name] = count
        yield {**event, 'state': 'done', 'count': count}

    def events(self):
        yield from contest_tools.plan(self)
        for tool in self.plan:
            yield from self.execute(tool, 'local')
        with self.read():
            result = self.result()
        yield {'type': 'done', 'result': result}

    def result(self):
        confirmed = {'year': self.year, 'team': self.team}
        suggested, self.citations = _suggested(self.profiles, self.body.question, self.cards, confirmed)
        if self.slot:
            self.slot['title'] = _title(self.body.question)
        return {'version': self.version, 'mode': self.mode, 'modelNote': self.model_note,
                'sources': review.excerpts(self.notices + self.awards),
                'web': self.sites, 'webNote': self.web_note or (
                    '联网未开启，未查官网。' if '官网' in self.body.question and not self.body.online else ''),
                'cards': self.cards, 'calendar': self.slot,
                'preferences': _current_filters(self.body.question, self.prefs) if self.cards else {},
                'input': confirmed, 'suggested': suggested}


def _check_summary(card, suggested, preferences):
    checks = card['checks']
    missing = [r['label'] for r in checks if r['state'] == 'unknown' and r.get('field') not in suggested]
    failed = [r['label'] + (f"（{r['rule']}）" if r.get('rule') else '')
              for r in checks if r['state'] == 'no']
    for key, value in preferences.items():
        if key not in ('venue', 'timing'):
            continue
        if card[key] == 'unknown':
            missing.append('活动形式待核实' if key == 'venue' else '活动时间待核实')
        elif card[key] not in ('both', value):
            failed.append('不符合本次形式偏好' if key == 'venue' else '不符合本次时段偏好')
    if failed:
        status = '、'.join(failed)
    elif missing:
        status = '、'.join(missing)
    elif card['state'] == 'ok':
        status = '已核条件相符'
    else:
        status = '条件待确认'
    due = f"。报名截止 {card['due']}" if card['due'] else ''
    return f"《{card['title']}》{status}{due}。"


def chat_reply(scope, who, bid, text, online, read_state):
    """Use the same read-only checks as the panel. No transcript or agenda leaves this device."""
    if not bid:
        return {'text': '请先选择要核对的记忆库。', 'provider': 'local-planning', 'behavior': '本地核对', 'citations': []}
    question = Question(question=text, online=online)
    run = Run(scope, who, bid, question, read_state)
    run.prepare()
    for event in run.events():
        if event['type'] == 'done':
            result = event['result']
    calendar, cards, suggested = result['calendar'], result['cards'], result['suggested']
    lines = [_check_summary(card, suggested, result['preferences']) for card in cards[:3]]
    if len(cards) > 3:
        lines.append('其余项目可在核对条件时查看。')
    if not cards and 'eligibility' in run.executed:
        lines.append('当前库没找到对应通知，报名资格待核实。')
    if suggested:
        items = []
        if 'year' in suggested:
            items.append('大' + '一二三四五'[suggested['year'] - 1])
        if 'team' in suggested:
            items.append(f"{suggested['team']} 人组队")
        lines.append(f"你上次提到的是{'、'.join(items)}，这次也一样吗？")
    if result['webNote']:
        lines.append(result['webNote'])
    slots = calendar['slots'] if calendar else []
    if slots:
        times = '、'.join(s['start'].replace('T', ' ') + '–' + s['end'][11:] for s in slots)
        lines.append(f"{times} 有空，连续 {calendar['duration']} 分钟。尚未保存。")
    elif calendar and calendar['note'] and not (not cards and lines and '未找到可核对的公告' in calendar['note']):
        lines.append(calendar['note'])
    files = result['sources']
    reply = {'text': '\n'.join(lines) or '缺少可核对的依据，请先补充通知。',
             'provider': 'local-planning', 'behavior': '核对' if 'eligibility' in run.executed else '日程',
             'citations': run.citations, 'knowledge_versions': {d['id']: d['version'] for d in files}}
    if files:
        reply['knowledgeSources'] = files
    if result['web']:
        reply['webSources'] = [{'number': i, 'title': page['title'], 'url': page['url']}
                               for i, page in enumerate(result['web'], 1)]
        reply['webSourcesCited'] = True
    if cards or slots:
        reply['planning'] = {'version': result['version'], 'review': bool(cards),
                             'input': result['input'], 'suggested': suggested,
                             'calendar': calendar if slots else None}
    return reply


def register(app, scope, read_state):
    path = '/api/planning/{bid}/assistant'

    @app.get(path + '/version')
    def current(bid: str, request: Request, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        run = Run(scope, request, bid, Question(question='核对'), read_state)
        with run.read():
            return {'version': run.version}

    @app.post(path)
    def assist(bid: str, body: Question, request: Request):
        run = Run(scope, request, bid, body, read_state)
        run.prepare()

        def stream():
            try:
                for event in run.events():
                    yield json.dumps(event, ensure_ascii=False) + '\n'
            except HTTPException as error:
                yield json.dumps({'type': 'error', 'detail': error.detail}, ensure_ascii=False) + '\n'
            except Exception:
                yield json.dumps({'type': 'error', 'detail': '未能完成核对，请重试。'}, ensure_ascii=False) + '\n'

        return StreamingResponse(stream(), media_type='application/x-ndjson',
                                 headers={'Cache-Control': 'private, no-store', 'X-Accel-Buffering': 'no'})
