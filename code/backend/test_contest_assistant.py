from datetime import datetime
import json

import pytest

import agenda
import contest_assistant as assistant
import knowledge_web
import main
from test_memory import action, client, rows, send
from test_knowledge_workspace import upload
from test_agenda import put

BASE = '/api/planning/life/assistant'
TITLE = '星帆杯设计竞赛'
BODY = '仅允许大二学生参加。每队限3人。须持英语四级证书。\n报名截止：2027年1月14日17:00。'
QUESTION = '星帆杯能报名吗？帮我找明天上午两小时的准备空档。'


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(agenda, '_now', lambda: datetime(2027, 1, 10, 8, 12))


def events(client, q, **opts):
    resp = client.post(BASE, json={'question': q, **opts})
    resp.raise_for_status()
    assert 'no-store' in resp.headers['cache-control']
    return [json.loads(line) for line in resp.iter_lines()]


def ask(client, q=QUESTION, **opts):
    messages = events(client, q, **opts)
    assert messages[-1]['type'] == 'done', messages
    return messages[-1]['result']


def setup(client):
    upload(client, TITLE, BODY)
    upload(client, '外语成绩单', '大学英语四级合格证书。', kind='award')
    upload(client, '数学奖状', '绝对不应出现的其他库', kind='award', bid='study')
    upload(client, '无关杯竞赛', '仅限大三。报名截止：2027年2月3日18:00。')


def school(client):
    client.put('/api/knowledge/life/school', json={'name': '测试大学', 'url': 'https://test.edu.cn'}).raise_for_status()


def test_dependencies_real_calendar_and_no_writes(client):
    setup(client)
    put(client)
    before = client.get('/api/data/export?library_id=life').json()
    resp = events(client, QUESTION, year=2, team=3)
    assert [s['tool'] for s in resp if s.get('state') == 'done'] == [
        'notices', 'certificates', 'eligibility', 'schedule']
    result = resp[-1]['result']
    assert result['cards'][0]['state'] == 'ok', result
    assert len(result['cards']) == 1 and len(result['sources']) == 2
    assert result['calendar']['slots'] == []  # 8–9 and 10:30–12 both shorter than two hours.
    assert ask(client, QUESTION.replace('两小时', '1小时'), year=2, team=3)['calendar']['slots'][0] == {
        'start': '2027-01-11T08:00', 'end': '2027-01-11T09:00'}
    assert '绝对不应出现' not in str(result)
    after = client.get('/api/data/export?library_id=life').json()
    with main.db() as c:
        assert c.execute('SELECT count(*) FROM agenda_items').fetchone()[0] == 1
        assert c.execute('SELECT count(*) FROM messages').fetchone()[0] == 0
    assert before['knowledge'] == after['knowledge']


@pytest.mark.parametrize('year,team,expected', [(2, 3, 'ok'), (2, 2, 'ok'), (1, 2, 'no'), (2, 4, 'no'),
                                                 (None, 2, 'unknown'), (2, None, 'unknown')])
def test_eligibility(client, year, team, expected):
    setup(client)
    result = ask(client, year=year, team=team)
    assert result['cards'][0]['state'] == expected, result['cards']


def test_missing_cert_does_not_disqualify_and_private_lines_hidden(client):
    upload(client, TITLE, BODY)
    upload(client, '证明', '证书编号：1122334455\n未通过英语四级考试。', kind='award')
    upload(client, '健康资料', '英语四级证书', kind='award')
    result = ask(client, year=2, team=2)
    assert result['cards'][0]['state'] == 'unknown'
    assert all(t not in str(result) for t in ('健康资料', '1122334455'))
    assert '级待核实' in str(result)


def test_deadline_conflict_no_schedule(client):
    setup(client)
    upload(client, TITLE+'通知', '报名截止：2027年1月19日09:00。')
    result = ask(client, year=2, team=2)
    assert result['cards'][0]['conflict'] and result['calendar']['slots'] == []
    upload(client, TITLE+'更正公告', '报名截止改为2027年1月20日16:00。')
    result = ask(client, year=2, team=2)
    assert result['cards'][0]['due'] == '2027-01-20 16:00'


def test_no_schedule_for_missing_time_or_past(client):
    upload(client, TITLE, BODY.replace('17:00', ''))
    result = ask(client, '星帆杯报名前找1小时空档')
    assert not result['calendar']['slots'] and '不完整' in result['calendar']['note']
    upload(client, TITLE+'更正公告', '报名截止改为2027年1月9日18:00。')
    result = ask(client, year=2, team=2)
    assert result['cards'][0]['state'] == 'no' and not result['calendar']['slots']


def test_no_web_when_off_or_declined_and_no_private_lookup(client, monkeypatch):
    setup(client)
    school(client)
    calls = []

    def search(q):
        calls.append(q)
        return [{'title': '校内通知', 'url': 'https://test.edu.cn/n1', 'content': '近期比赛'},
                {'title': '站外', 'url': 'https://invalid.example/n2', 'content': '站外内容'}]

    monkeypatch.setattr(knowledge_web.web_search, 'search', search)
    assert not ask(client, '只查学校官网近期竞赛')['sources']
    assert not ask(client, '不要查官网，核对参赛资格', online=True)['web']
    assert calls == []
    result = ask(client, '只查学校官网近期竞赛，我的昵称阿雨', online=True)
    assert len(result['web']) == 1 and not result['sources'] and not result['cards']
    assert len(calls) == 1 and 'site:test.edu.cn' in calls[0] and '阿雨' not in calls[0]


def test_remove_during_lookup_discards_result(client, monkeypatch):
    doc = upload(client, TITLE, BODY)
    school(client)

    def remove(*args, **kw):
        client.delete('/api/knowledge/life/files/'+doc['id'], params={'version': doc['version']}).raise_for_status()
        return [], '没有公告'

    monkeypatch.setattr(knowledge_web, 'official_lookup', remove)
    response = events(client, '查一下学校官网，核对星帆杯报名资格', online=True)
    assert response[-1]['type'] == 'error' and '变化' in response[-1]['detail']
    assert TITLE not in str(response)


def test_version_and_input_boundaries(client):
    old = ask(client)['version']
    get = lambda: client.get(BASE+'/version').json()['version']
    assert get() == old
    upload(client, '其他文件', BODY, bid='study')
    assert get() == old
    upload(client, TITLE, BODY)
    assert get() != old
    for payload in ({'year': True}, {'team': 0}, {'model': 'true'}, {'url': 'https://example.com'},
                    {'question': ' '}, {'question': '手机号'}, {'question': '字'*501}):
        assert client.post(BASE, json={'question': QUESTION, **payload}).status_code == 422
    assert client.post('/api/planning/wrong/assistant', json={'question': QUESTION}).status_code == 404


@pytest.mark.parametrize('question,duration', [('根据通知和证书核对我能报哪些比赛，找一小时准备。', 60),
                                                ('明天抽半个小时', 30), ('今晚留45分钟', 45)])
def test_natural_slot_prompts(client, question, duration):
    setup(client)
    result = ask(client, question)
    assert result['calendar']['duration'] == duration


@pytest.mark.parametrize('notice,venue,timing', [
    ('比赛形式：线上。活动时间：周六。', 'online_only', 'weekend_only'),
    ('活动时间为周末，比赛方式为线下。', 'onsite_only', 'weekend_only'),
    ('仅线上报名。提交时间：周一。', 'unknown', 'unknown'),
    ('比赛形式：线上或线下任选。', 'both', 'unknown'),
    ('比赛线下，暂定工作日。', 'unknown', 'unknown'),
    ('比赛线上。比赛线下。比赛周三。', 'unknown', 'weekday_only'),
])
def test_what_if_does_not_infer_mode_from_submission(client, notice, venue, timing):
    upload(client, TITLE, BODY + '\n' + notice)
    result = ask(client, year=2, team=3)
    card = result['cards'][0]
    assert (card['venue'], card['timing']) == (venue, timing)
    rules = {s['field']: s for s in card['checks'] if 'field' in s}
    assert rules['team']['high'] == 3 and rules['year']['years'] == [2]
    assert card['state'] == 'unknown' and result['preferences'] == {}


def test_merged_table_does_not_mix_events_or_teams(client):
    from test_attachment_layout import formatted
    doc = upload(client, '赛事汇总', formatted())
    result = ask(client, '我能报哪些比赛？', team=3)
    fly, bamboo = sorted(result['cards'], key=lambda c: c['due'])
    assert fly['title'] == '飞鱼杯' and fly['due'] == '2027-04-02 13:00' and fly['state'] == 'ok'
    assert bamboo['title'] == '石竹杯' and bamboo['due'] == '2027-04-05 17:00' and bamboo['state'] == 'no'
    assert fly['id'] != bamboo['id'] and fly['sources'] == bamboo['sources'] == [doc['id']]
    assert len(result['sources']) == 1 and result['sources'][0]['title'] == '赛事汇总'
    single = ask(client, '石竹杯能报名吗？', team=2)
    assert len(single['cards']) == 1 and single['cards'][0]['state'] == 'ok'
    assert '飞鱼杯' not in str(single)


@pytest.mark.parametrize('extra', ['仅限软件工程专业。', '须为已注册在读学生。', '资格要求：校内选拔通过者。',
                                   '须经学院审核。', '需要提交指导教师推荐信。', '参赛成员限女性。'])
def test_unhandled_requirements_never_look_confirmed(client, extra):
    upload(client, TITLE, '年级不限。报名截止：2027年2月18日17:00。' + extra)
    card, = ask(client, '星帆杯能报吗？')['cards']
    assert card['state'] == 'unknown' and '待核实' in str(card['checks'])


def test_no_approval_from_an_unrelated_certificate(client):
    upload(client, TITLE, '仅限大二。须持有计算机二级。报名截止：2027年2月18日17:00。')
    upload(client, '外语成绩单', '英语四级证书。', kind='award')
    assert ask(client, '星帆杯能报吗？', year=2)['cards'][0]['state'] == 'unknown'
    upload(client, '计算机等级证书', '计算机二级考试通过。', kind='award')
    assert ask(client, '星帆杯能报吗？', year=2)['cards'][0]['state'] == 'ok'


def test_personal_inputs_come_from_this_question_or_fields_only(client):
    setup(client)
    current = ask(client, '我是大二，我们队三人，只看线上比赛，只考虑周末，星帆杯能报吗？')
    assert current['input'] == {'year': 2, 'team': 3} and current['cards'][0]['state'] == 'ok'
    assert current['preferences'] == {'venue': 'online_only', 'timing': 'weekend_only'}
    other = ask(client, '如果我是大二，不只看线上，星帆杯能报吗？')
    assert other['input'] == {'year': None, 'team': None} and other['preferences'] == {}
    prompt = '我大二，我们3人，星帆杯能报吗？'
    overridden = ask(client, prompt, year=1, team=4)
    assert overridden['input'] == {'year': 1, 'team': 4} and overridden['cards'][0]['state'] == 'no'


@pytest.mark.parametrize('prompt,minutes', [
    ('帮我找一个半小时', 90), ('找1.5小时', 90), ('明早安排一小时半', 90),
    ('找两小时十五分钟的空档', 135), ('帮我留1小时30分钟', 90),
    ('明天抽四十五分钟', 45), ('明晚找一刻钟', 15), ('明天下午给我安排半小时', 30)])
def test_mixed_duration(client, prompt, minutes):
    result = ask(client, prompt)['calendar']
    assert result['duration'] == minutes
    assert result['slots']
    slot = result['slots'][0]
    assert (datetime.fromisoformat(slot['end']) - datetime.fromisoformat(slot['start'])).seconds == minutes * 60


@pytest.mark.parametrize('prompt,stamp', [
    ('2027年1月13日下午找90分钟', '2027-01-13T12:00'),
    ('2027-01-14 早上找1小时', '2027-01-14T08:00'),
    ('下周三晚上找一个半小时', '2027-01-13T18:00'),
    ('后天上午找1小时', '2027-01-12T08:00'),
    ('下周末找1小时', '2027-01-16T08:00')])
def test_respect_exact_date_or_weekday(client, prompt, stamp):
    first, *others = ask(client, prompt)['calendar']['slots']
    assert first['start'] == stamp
    if '周末' not in prompt:
        assert all(s['start'][:10] == stamp[:10] for s in others)


@pytest.mark.parametrize('prompt', ['2027-02-31 找1小时', '2027年1月8日找1小时', '1月14日找1小时',
                                     '明天和后天找1小时', '2027-06-01和2027-06-05找1小时', '找1.111小时空档'])
def test_uncertain_day_or_duration_stays_empty(client, prompt):
    result = ask(client, prompt)['calendar']
    assert not result['slots'] and result['note']


@pytest.mark.parametrize('prompt,starts,ends', [
    ('明晚七点到九点找一个半小时', '19:00', '20:30'),
    ('明天下午2点半到4点找45分钟', '14:30', '15:15'),
    ('后天10:15开始腾半小时', '10:15', '10:45'),
    ('明天16:00以后找1小时', '16:00', '17:00')])
def test_actual_clock_constraints(client, prompt, starts, ends):
    result = ask(client, prompt)['calendar']
    slot = result['slots'][0]
    assert slot['start'].endswith(starts) and slot['end'].endswith(ends)


def test_exact_clock_cannot_ignore_user_calendar_or_wrap_overnight(client):
    put(client)
    for prompt in ('明天9点找一小时', '明天晚上11点半找一小时', '明天25:15找一小时', '明天17点到18点找两小时'):
        assert not ask(client, prompt)['calendar']['slots']


def test_unchanged_rule_in_correction_needs_original(client):
    upload(client, TITLE+'更正公告', '报名截止时间改为2027年1月19日16:00。作品提交时间与参赛条件不变。')
    assert ask(client, year=2, team=3)['cards'][0]['state'] == 'unknown'
    upload(client, TITLE+'通知', '仅限大二学生参加。每队最多3人。报名截止时间为2027年1月18日17:00。')
    card, = ask(client, year=2, team=3)['cards']
    assert card['due'] == '2027-01-19 16:00' and card['state'] == 'ok'
    assert ask(client, year=2, team=4)['cards'][0]['state'] == 'no'


CHAT_TIME = '帮我看一下我的日程，明天下午哪段时间有连续90分钟的空档？不要和已有安排冲突。'
TOGETHER = '我们能不能报星帆杯？顺便查一下，明天下午有哪连续90分钟能开会，别跟课冲突。'


def courses(client):
    for title, at in [('设计课', '13:00'), ('讨论课', '16:00')]:
        put(client, {'title': title, 'start': '2027-01-11T' + at, 'duration': 90})


def student(client):
    for statement in ['我在绵阳城市学院读大二。', '我是星帆杯的队长。我们队一共三个人。', '我喜欢看电影。']:
        reply, _ = send(client, statement)
        reply.raise_for_status()
        assert reply.json()['created']


def test_plain_chat_calendar_stays_private_and_read_only(client, monkeypatch):
    courses(client)
    student(client)
    setup(client)
    def no_network(*args, **kwargs):
        pytest.fail('plain schedule is local')
    monkeypatch.setattr(main, 'generate_reply', no_network)
    monkeypatch.setattr(main, 'judge_memories', no_network)
    monkeypatch.setattr(main.deepseek, 'generate', no_network)
    monkeypatch.setattr(main.web_search, 'search', no_network)
    for online in (False, True):
        reply, request = send(client, CHAT_TIME, webSearch=online, conversation='day')
        result = reply.json()
        assert '14:30–16:00' in result['text'] and result['provider'] == 'local-planning'
        assert not result['citations'] and not result.get('knowledgeSources')
        assert '设计课' not in str(result) and not result['created']
        assert client.post('/api/turn', json=request).json() == result
        with main.db() as c:
            inputs = json.loads(c.execute('SELECT result FROM turns WHERE id=?', (request['id'],)).fetchone()[0])['input_sources']
            assert not any(inputs.values())
    other = send(client, CHAT_TIME, 'study')[0].json()
    assert '14:30–16:00' not in other['text']
    assert '选择' in send(client, CHAT_TIME, None)[0].json()['text']
    assert len(client.get('/api/planning/life/agenda?week=2027-01-11').json()) == 2
    monkeypatch.setattr(main, 'judge_memories', lambda _: [])
    def reply_after(text, mode, memories, history):
        assert '14:30' not in str(history)
        return {'text': '聊聊吧', 'provider': 'test', 'behavior': mode, 'citations': []}
    monkeypatch.setattr(main, 'generate_reply', reply_after)
    assert send(client, '我想聊会儿天。', conversation='day')[0].status_code == 200


def test_assistant_suggests_only_then_checks_and_saves_once(client):
    courses(client)
    setup(client)
    student(client)  # Existing notices must not be sent while simply stating a personal fact.
    upload(client, TITLE + '更正公告', '报名截止时间由2027年1月14日17:00调整为2027年1月16日18:00。')
    original, request = send(client, TOGETHER)
    text, plan = original.json()['text'], original.json()['planning']
    assert '2027-01-16 18:00' in text and '14:30–16:00' in text
    assert '大二' in text and '3 人' in text and '已核条件相符' not in text
    assert len(original.json()['citations']) == 2 and len(original.json()['knowledgeSources']) == 3
    panel = ask(client, TOGETHER)
    assert panel['input'] == {'year': None, 'team': None} and panel['cards'][0]['state'] == 'unknown'
    assert plan['suggested'] == panel['suggested'] == {'year': 2, 'team': 3}
    assert plan['version'] == panel['version'] and plan['calendar']['title'] == '星帆杯 · 开会'
    assert plan['calendar'] == panel['calendar']
    assert ask(client, TOGETHER, revision=plan['version'], **plan['suggested'])['cards'][0]['state'] == 'ok'
    assert ask(client, TOGETHER, year=2, team=4)['cards'][0]['state'] == 'no'
    assert ask(client, TOGETHER)['suggested'] == plan['suggested']
    appointment = {'title': plan['calendar']['title'], 'duration': 90, 'start': plan['calendar']['slots'][0]['start'],
                   'assistantVersion': plan['version']}
    assert client.put('/api/planning/study/agenda', json=appointment).status_code == 409
    assert put(client, appointment)['end'] == '2027-01-11T16:00'
    assert client.put('/api/planning/life/agenda', json=appointment).status_code == 409
    assert client.post('/api/turn', json=request).status_code == 409
    assert '没有足够' in send(client, CHAT_TIME)[0].json()['text']


def test_old_confirmation_and_open_slot_invalid_after_withdrawal(client):
    student(client)
    setup(client)
    original = ask(client, TOGETHER)
    action(client, next(m for m in rows(client) if '大二' in m['content']), 'reject')
    stale = client.post(BASE, json={'question': TOGETHER, 'revision': original['version'], **original['suggested']})
    assert stale.status_code == 409 and '变化' in stale.json()['detail']
    assert ask(client, TOGETHER)['suggested'] == {'team': 3}
    slot = original['calendar']['slots'][0]
    assert client.put('/api/planning/life/agenda', json={'title': '开会', 'duration': 90,
        'start': slot['start'], 'assistantVersion': original['version']}).status_code == 409


def test_conflicting_year_and_team_from_another_contest_not_assumed(client):
    student(client)
    send(client, '我是大三学生。')
    setup(client)
    assert ask(client, TOGETHER)['suggested'] == {'team': 3}
    assert ask(client, '无关杯竞赛能报吗？')['suggested'] == {}
    assert ask(client, '我大二，我们队2个人，' + TOGETHER)['suggested'] == {}
    assert ask(client, '如果我是大二，' + TOGETHER)['suggested'] == {}
    assert ask(client, '不要参考我的个人资料，' + TOGETHER)['suggested'] == {}


@pytest.mark.parametrize('q', ['提醒我明天下午找90分钟的空档。', '怎么用日程找空档？', '我最近好像没什么空闲。', '空闲时间有什么适合看的书？',
                               '不要查看我的日程，明天有哪些空档？', '请不要参考个人资料，' + CHAT_TIME])
def test_does_not_hijack_other_conversations(q):
    assert not assistant.chat_intent(q)


@pytest.mark.parametrize('question', ['明天下午有空吗', '明天下午有哪连续90分钟能开会', '帮我找明天下午开会的空档'])
def test_short_calendar_phrasings_are_not_generic_chat(client, question):
    courses(client)
    result = send(client, question)[0].json()
    assert 'planning' in result and '14:30' in result['text']
    assert '设计课' not in result['text'] and result['citations'] == []


def test_chat_explains_which_eligibility_limit_was_missed(client):
    upload(client, TITLE, '报名对象仅限大二学生，每队最多3人。报名截止2027年1月14日。')
    result = send(client, '我读大二，我们队一共四个人，我们能不能报星帆杯？')[0].json()
    assert '4 人组队不符' in result['text'] and '最多3人' in result['text']
    assert '大二年级不符' not in result['text'] and result['knowledgeSources']
