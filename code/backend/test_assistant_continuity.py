"""Conversation-level regressions for a scoped, long-lived personal assistant."""
import pytest

import main
from test_memory import client, rows, send, action


def active(c, bid='life'):
    return [m['content'] for m in rows(c, bid) if m['status'] == 'active']


def test_stop_in_chat_is_local_scoped_retry_safe_and_not_another_preference(client, monkeypatch):
    statement = '我喜欢喝桂花乌龙茶。'
    send(client, statement, 'study')
    send(client, '我喜欢木茶几。')
    send(client, statement, conversation='a')
    send(client, '你记得我的偏好吗？', conversation='a')
    monkeypatch.setattr(main, 'generate_reply', lambda *args: pytest.fail('local only'))
    monkeypatch.setattr(main, 'judge_memories', lambda *args: pytest.fail('not a fact'))
    response, payload = send(client, '请忘掉我对茶的所有喜好，以后不要再根据它们给我推荐。', conversation='a', webSearch=True)
    assert response.json()['provider'] == 'local-memory'
    assert response.json()['created'] == []
    assert client.post('/api/turn', json=payload).json() == response.json()
    assert active(client) == ['我喜欢木茶几'] and len(rows(client)) == 2
    assert active(client, 'study') == ['我喜欢喝桂花乌龙茶']
    assert '乌龙茶' not in client.get('/api/context-summary?library_id=life').text
    monkeypatch.setattr(main, 'judge_memories', lambda *args: [])
    def ensure_no_old(text, mode, memories, history):
        assert '乌龙茶' not in str([memories, history])
        return {'text': '未找到', 'provider': 'test', 'behavior': mode, 'citations': []}
    monkeypatch.setattr(main, 'generate_reply', ensure_no_old)
    for cid in ('a', 'b'):
        assert send(client, '我喜欢什么茶？', conversation=cid)[0].status_code == 200


def test_new_preference_stops_only_the_explicitly_replaced_choice(client, monkeypatch):
    send(client, '我喜欢喝咖啡。')
    send(client, '我喜欢喝桂花乌龙茶。')
    change = '我改主意了，现在不喜欢桂花乌龙茶了，以后最喜欢的是茉莉花茶。'
    monkeypatch.setattr(main, 'judge_memories', lambda t: [
        {'kind': 'preference', 'quote': '现在不喜欢桂花乌龙茶了'},
        {'kind': 'preference', 'quote': '以后最喜欢的是茉莉花茶'}])
    assert send(client, change)[0].status_code == 200
    assert '我喜欢喝桂花乌龙茶' not in active(client)
    assert '以后最喜欢的是茉莉花茶' in active(client) and '我喜欢喝咖啡' in active(client)
    send(client, '请把我爱喝什么茶这条记忆忘掉。')
    assert active(client) == ['我喜欢喝咖啡']


@pytest.mark.parametrize('text', ['我今天不喜欢喝绿茶了。','我也喜欢喝咖啡。','如果我不喜欢绿茶了呢？',
                                  '不要忘记我喜欢绿茶。','他说“忘掉我喜欢绿茶”。','请忘掉所有记忆。'])
def test_no_unintended_bulk_or_hypothetical_withdrawal(client, text):
    send(client, '我喜欢喝绿茶。')
    send(client, text)
    assert '我喜欢喝绿茶' in active(client)


@pytest.mark.parametrize('question', [
    '17加25等于几？只回答数字。', '你算算，17 × 25 是多少？', 'Python 怎么读文件？',
    '请不要参考我的任何个人记忆或个人资料，猜猜我平时喝什么？', '只根据本轮问题回答，茶的分类有哪些？',
])
def test_isolated_question_does_not_forward_any_private_input(client, monkeypatch, question):
    send(client, '我喜欢喝桂花乌龙茶。', conversation='a')
    client.put('/api/knowledge/life/school', json={'name': '茶艺学院'}).raise_for_status()
    def unexpected(*args, **kwargs):
        pytest.fail('no side channel for personal information')
    def independent(text, mode, memories, history):
        assert not memories and not history
        return {'text': '回答', 'provider': 'test', 'behavior': mode, 'citations': []}
    monkeypatch.setattr(main, 'judge_archive', unexpected)
    monkeypatch.setattr(main, 'knowledge_snapshot', unexpected)
    monkeypatch.setattr(main, 'judge_memories', unexpected)
    monkeypatch.setattr(main, 'generate_reply', independent)
    assert send(client, question, conversation='a')[0].json()['created'] == []


def test_unrelated_rows_do_not_fill_remaining_context():
    data = [{'content':'我喜欢喝乌龙茶','kind':'preference'}, {'content':'我喜欢打网球','kind':'preference'}]
    assert main.memory_retrieval.select_memories('我喜欢蓝莓。', data) == []
    assert main.memory_retrieval.select_memories('推荐一杯适合我的茶？', data) == data[:1]
    assert main.memory_retrieval.select_memories('继续写这个程序', data) == []
    assert main.memory_retrieval.select_memories('你记得我什么？', data) == data


def test_old_goal_survives_unrelated_chatter_and_opt_out(client):
    goal = send(client, '我计划明年春天完成一本手绘植物图鉴。')[0].json()['created'][0]
    send(client, '我习惯每天晚上画一片树叶。')
    for i in range(16):
        send(client, f'我喜欢第{i}号窗帘。')
    q = '今晚只有十分钟，给我挑一件最贴合我长期目标的小事。'
    available = rows(client)
    data = main.memory_retrieval.select_memories(q, available)
    assert {m['content'] for m in data} == {'我计划明年春天完成一本手绘植物图鉴', '我习惯每天晚上画一片树叶'}
    assert '图鉴' in client.get('/api/context-summary?library_id=life').json()['summary']
    assert main.memory_retrieval.select_memories('今天只想休息，别让我学习。', available) == []
    assert main.memory_retrieval.select_memories('17加25是多少？', available) == []
    action(client, next(m for m in available if m['id'] == goal), 'change_goal')
    assert '图鉴' not in client.get('/api/context-summary?library_id=life').json()['summary']


def test_temporary_requests_are_not_lasting_goals(client, monkeypatch):
    parts = ['今晚只有十分钟', '给我挑一件最贴合我长期目标的小事', '只说一句']
    monkeypatch.setattr(main, 'judge_memories', lambda _: [{'quote': s, 'kind': 'goal'} for s in parts])
    send(client, '，'.join(parts) + '。')
    assert rows(client) == []


def test_school_in_a_grade_sentence_and_conflicting_settings(client):
    send(client, '我在绵阳城市学院读大二。')
    assert '绵阳城市学院' in send(client, '我是什么学校的？')[0].json()['text']
    client.put('/api/knowledge/life/school', json={'name':'绵阳城市学院'}).raise_for_status()
    send(client, '我现在就读于青松艺术学院。')
    answer = send(client, '我是哪个学校的？')[0].json()
    assert '青松艺术学院' in answer['text'] and '绵阳城市学院' in answer['text'] and '？' in answer['text']
    assert answer['citations'] and answer['schoolSource']['name'] == '绵阳城市学院'
    for q in ('我转学后在什么学校读书？只用一句话。', '你还记得我在哪读大二吗？'):
        same = send(client, q, webSearch=True)[0].json()
        assert same['text'] == answer['text'] and same['citations'] == answer['citations']


def test_books_are_not_automatically_a_story(client):
    send(client, '我喜欢看悬疑小说。我习惯坐地铁。')
    assert set(active(client)) == {'我喜欢看悬疑小说','我习惯坐地铁'}
    send(client, '小说里的人物说。我喜欢开飞机。')
    assert '我喜欢开飞机' not in active(client)


def test_reconfirmation_renews_but_a_query_cache_and_backfill_do_not(client, monkeypatch):
    start = main.now()
    clock = [start]
    monkeypatch.setattr(main, 'now', lambda: clock[0])
    seed = '我喜欢用彩铅画水彩风景。'
    first, p = send(client, seed)
    m, = rows(client)
    original = m['expires']
    clock[0] += 89 * 86400000
    send(client, '你记得我喜欢什么？')
    client.post('/api/turn', json=p).raise_for_status()
    assert rows(client)[0]['expires'] == original
    repeat, payload = send(client, seed)
    assert repeat.json()['extraction'] == 'renewed'
    latest, = rows(client)
    assert latest['id'] == m['id'] and latest['expires'] == clock[0] + main.MEMORY_TTL
    clock[0] += 2 * 86400000
    assert rows(client)[0]['status'] == 'active'
    assert client.post('/api/turn', json=payload).json() == repeat.json()
    assert rows(client)[0]['expires'] == latest['expires']
    clock[0] += main.MEMORY_TTL
    assert not active(client)
    with main.db() as conn:
        assert not main.record_candidates(conn, m['owner'], 'life', payload['id'], main.extract(seed), clock[0])
    assert not active(client)
    renewed, new_source = send(client, seed)
    new, old = rows(client)
    assert renewed.json()['created'] == [new['id']] and new['source'] == new_source['id']
    assert old['status'] == 'expired' and len(active(client)) == 1
    assert new['id'] in send(client, '你记得我什么？')[0].json()['citations']


@pytest.mark.parametrize('reason', ['reject', 'change_goal', 'forget'])
def test_expired_revocations_do_not_resurface(client, reason, monkeypatch):
    seed = '我喜欢喝桂花乌龙茶。'
    send(client, seed)
    if reason == 'forget':
        send(client, '请忘掉我对茶的所有喜好。')
    else:
        action(client, rows(client)[0], reason)
    stamp = main.now() + main.MEMORY_TTL * 2
    monkeypatch.setattr(main, 'now', lambda: stamp)
    assert not send(client, seed)[0].json()['created']
    assert not active(client)


def test_quoted_request_withdraws_renewed_fact_from_other_threads(client, monkeypatch):
    seed = '我喜欢喝桂花乌龙茶。'
    send(client, seed, conversation='first')
    send(client, seed, conversation='again')
    result = send(client, '请忘记“我喜欢喝桂花乌龙茶”这条记忆。', conversation='end')[0].json()
    assert result['provider'] == 'local-memory' and not active(client)
    def read(text, mode, memories, history):
        assert '乌龙茶' not in str([memories, history])
        return {'text': '不知道。', 'behavior': mode, 'provider': 'test', 'citations': []}
    monkeypatch.setattr(main, 'generate_reply', read)
    for cid in ('first', 'again', 'end'):
        send(client, '你还记得我爱喝的饮料吗？', conversation=cid)[0].raise_for_status()


def test_recall_skips_extraction_but_mixed_statement_still_records(client, monkeypatch):
    send(client, '我喜欢用彩铅画水彩风景。')
    calls = []
    def choose(text):
        calls.append(text)
        return [{'quote': '我喜欢用炭笔画人像', 'kind': 'preference'}]
    monkeypatch.setattr(main, 'judge_memories', choose)
    before = rows(client)[0]['expires']
    result = send(client, '你记得我喜欢用什么工具来画画吗？不记得就说不知道。只说一句。')[0].json()
    assert '彩铅' in result['text'] and result['extraction'] == 'lookup_only'
    assert not calls and rows(client)[0]['expires'] == before
    send(client, '你记得我喜欢用什么工具吗？我喜欢用炭笔画人像。')
    assert len(calls) == 1 and '我喜欢用炭笔画人像' in active(client)


def test_challenge_does_not_volunteer_unrelated_sensitive_goal(client, monkeypatch):
    client.put('/api/permissions', json={'health': True}).raise_for_status()
    send(client, '我计划每天记录健康状态。')
    def unrelated(*args):
        pytest.fail('unrelated goal should not be proposed or used')
    def reply(text, mode, memories, history):
        assert not memories
        return {'text': '好。', 'behavior': mode, 'provider': 'test', 'citations': []}
    monkeypatch.setattr(main, 'generate_reply', reply)
    monkeypatch.setattr(main, 'nominate_challenge', unrelated)
    send(client, '我决定停止学习英语。', mode='挑战')[0].raise_for_status()


@pytest.mark.parametrize('q', [
    '这轮别用我的个人信息，推荐一种饮料。', '不用我之前的个人资料，只帮我选饮料。',
    '不要参考我的个人情况，推荐一杯茶。', '请忽略之前的聊天记录。推荐一种茶。',
])
def test_private_opt_out_overrides_match(q):
    assert main.memory_policy.omit_personal(q)


def test_time_budget_and_club_roles_do_not_match_unrelated_plans():
    rows = [{'kind': kind, 'content': text} for kind, text in (
        ('fact', '我负责界面设计'), ('goal', '我这周在备考英语四级'),
        ('preference', '我喜欢用电影对白练听力'), ('preference', '我喜欢提前十分钟到场'),
        ('fact', '我是拾叶社的活动记录员'), ('goal', '我计划明年春天完成一本手绘植物图鉴'),
        ('preference', '我习惯每天晚上画一片树叶'))]
    query = '今晚只有十分钟，给我挑一件最贴合我长期目标的小事。'
    assert main.memory_retrieval.select_memories(query, rows) == rows[-2:]
    q = '周六去拾叶社写生，按我的习惯我应该几点到、带什么？'
    assert {r['content'] for r in main.memory_retrieval.select_memories(q, rows)} == {r['content'] for r in rows[3:5]}


def test_reporting_a_habit_does_not_forward_similar_notice(client, monkeypatch):
    from test_knowledge_workspace import upload
    upload(client, '拾叶社春季写生活动安排', '拾叶社周六上午九点在青竹楼集合。活动记录员要携带绿色签到册。')
    def never(*args, **kwargs):
        pytest.fail('no file reference required')
    monkeypatch.setattr(main.knowledge, 'evidence', never)
    for line in ['我是拾叶社的活动记录员。我喜欢提前十分钟到场。', '我计划明年春天完成一本手绘植物图鉴。']:
        r = send(client, line)[0].json()
        assert not r.get('knowledgeSources') and r['created']


@pytest.mark.parametrize('selected', ['我喜欢看悬疑小说', '我通常坐地铁去学校', None])
def test_habit_survives_partial_model_selection_or_absence(client, monkeypatch, selected):
    monkeypatch.setattr(main, 'judge_memories', lambda _: [{'quote': selected, 'kind': 'preference'}] if selected else [])
    send(client, '我喜欢看悬疑小说。我通常坐地铁去学校。')
    assert set(active(client)) == {'我喜欢看悬疑小说', '我通常坐地铁去学校'}
    result = send(client, '你还记得我平时怎么去学校吗？只说一句。')[0].json()
    assert '地铁' in result['text']


@pytest.mark.parametrize('other', ['我室友通常坐地铁去学校。', '我平时怎么去学校？', '我通常坐地铁去学校？',
                                    '我平时坐什么车去学校。', '我今天坐了一次地铁。'])
def test_habit_supplement_does_not_guess(client, monkeypatch, other):
    monkeypatch.setattr(main, 'judge_memories', lambda _: [{'quote': '我喜欢看悬疑小说', 'kind': 'preference'}])
    send(client, '我喜欢看悬疑小说。' + other)
    assert active(client) == ['我喜欢看悬疑小说']


def test_two_habits_can_be_asked_separately_or_together_after_a_new_chat():
    reading = {'kind': 'preference', 'content': '我喜欢看悬疑小说'}
    subway = {'kind': 'fact', 'content': '我通常坐地铁去学校'}
    cycling = {'kind': 'preference', 'content': '我喜欢骑单车'}
    data = [cycling, reading, subway]
    select = main.memory_retrieval.select_memories
    assert select('我平时看什么小说？', data) == [reading]
    assert select('我平时怎么去学校？', data) == [subway]
    found = select('我喜欢看什么类型的小说？我平时怎么去学校？', data)
    assert len(found) == 2 and reading in found and subway in found
    assert not select('如何评价当代悬疑小说？', data)
