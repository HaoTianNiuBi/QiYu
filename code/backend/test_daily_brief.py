from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import main
from test_knowledge_workspace import upload
from test_memory import client, send


PATH = '/api/daily/life'
TODAY = '2026-12-16'


@pytest.fixture(autouse=True)
def clock_and_offline(monkeypatch):
    stamp = int(datetime.fromisoformat(TODAY + 'T12:00:00+08:00').timestamp() * 1000)
    monkeypatch.setattr(main, 'now', lambda: stamp)

    def no_network(*args, **kwargs):
        pytest.fail('The local digest must not trigger an external call')

    monkeypatch.setattr(main.deepseek, 'completion', no_network)
    monkeypatch.setattr(main.web_search, 'search', no_network)


def read(client):
    response = client.get(PATH)
    response.raise_for_status()
    assert response.headers['Cache-Control'] == 'private, no-store'
    assert response.json()['day'] == TODAY
    return response.json()['items']


def test_deadlines_scope_status_and_revisions(client):
    item = upload(client, '新月杯', '报名截止：2026年12月16日13:00。\n作品提交截止：2026年12月17日17:00。\n'
                  '报名截止：2026年12月16日13:00。')
    upload(client, '报名已过', '报名截止：2026年12月16日11:59。')
    upload(client, '尚早', '报名截止：2027年1月15日。')
    upload(client, '损失内容', '报名截止：2026年12月16日15:00。' + '无' * 60001)
    upload(client, '奖状', '报名截止：2026年12月16日15:00。', kind='award')
    upload(client, '另一库', '报名截止：2026年12月16日14:00。', bid='study')
    upload(client, '财务计划', '报名截止：2026年12月16日18:00。')
    upload(client, '未确定', '预计报名截止：2026年12月16日19:00。')
    version = client.get('/api/data/state').json()
    result = read(client)
    assert [i['id'] for i in result] == [item['id']] * 2
    assert [i['label'] for i in result] == ['报名截止', '作品提交截止']
    assert [i['deadline'] for i in result] == ['2026-12-16T13:00', '2026-12-17T17:00']
    assert client.get('/api/data/state').json() == version
    assert client.get('/api/daily/no-such-library').status_code == 404
    with TestClient(main.app) as other:
        assert other.get(PATH).status_code == 401
        other.post('/api/bootstrap').raise_for_status()
        other.put('/api/libraries', json={'id': 'life', 'name': '生活'}).raise_for_status()
        assert read(other) == []
    path = f"/api/knowledge/life/files/{item['id']}"
    client.put(path, json={'title': '新月杯', 'kind': 'notice', 'version': 1,
                           'text': '作品提交截止：2026年12月18日。'}).raise_for_status()
    updated, = read(client)
    assert updated['dueDay'] == '2026-12-18'
    assert updated['version'] == 2 and 'deadline' not in updated and '原文未写明时刻' in updated['detail']
    client.delete(path + '?version=2').raise_for_status()
    assert not read(client)


def test_before_an_action_is_a_deadline_only_when_the_action_is_clear(client):
    upload(client, '青禾杯校赛', '请于2026年12月29日17:00前完成报名。')
    upload(client, '白露杯初赛', '报名截止时间为2026年12月29日17:00。')
    upload(client, '结果', '2026年12月29日前公布报名结果。报名系统将于2026年12月20日前开放。')
    upload(client, '待定', '预计于2026年12月29日前完成报名。')
    upload(client, '隐私', '请于2026年12月29日前提交作品，附学号。')
    upload(client, '年份未知', '请于12月29日前完成报名。')
    result = read(client)
    assert sorted(item['title'] for item in result) == ['白露杯初赛', '青禾杯校赛']
    assert all(item['label'] == '报名截止' and item['deadline'] == '2026-12-29T17:00' for item in result)


def test_registration_and_submission_stay_separate_without_inventing_a_clock(client):
    upload(client, '甲', '报名开始时间改为2026年12月20日。报名截止时间为2026年12月23日。\n作品提交截止：2026年12月27日。')
    upload(client, '乙', '请于2026年12月23日前完成报名并提交报名表。作品上传截止：2026年12月27日。')
    upload(client, '丙', '报名时间：2026年12月21日至12月23日。\n报名成功后，请于12月28日前上传作品。')
    result = read(client)
    assert len(result) == 6
    assert all('deadline' not in item for item in result)
    assert {(item['title'], item['label'], item['dueDay']) for item in result} == {
        *((title, '报名截止', '2026-12-23') for title in '甲乙丙'),
        ('甲', '作品提交截止', '2026-12-27'), ('乙', '作品提交截止', '2026-12-27'),
        ('丙', '作品提交截止', '2026-12-28'),
    }


def test_midnight_deadlines_and_private_lines(client, monkeypatch):
    upload(client, '新月杯', '报名截止：\n2026-12-16 24:00\n'
                       '作品提交截止：2026-12-17 10:00\n报名截止：2026-12-19 09:00 财务\n'
                       + '无' * 511 + '学号 作品截止：2026-12-20 21:00')
    before = read(client)
    assert [i['deadline'] for i in before] == ['2026-12-17T00:00', '2026-12-17T10:00']
    stamp = datetime.fromisoformat('2026-12-16T16:01:00+00:00').timestamp() * 1000
    monkeypatch.setattr(main, 'now', lambda: int(stamp))
    after = client.get(PATH).json()
    assert after['day'] == '2026-12-17'
    assert [i['detail'] for i in after['items']] == ['今天 10:00']


def test_corrected_deadline_and_weekday_clock_in_flattened_notice(client):
    upload(client, '更新公告', '报名截止时间为2026年12月22日17:00（北京时间），现变更至2026年12月26日（周六）下午5点半。')
    upload(client, '分阶段', '报名截止：2026年12月22日17:00 作品上传截止：2026年12月25日18:00。')
    assert [(i['title'], i['label'], i['deadline']) for i in read(client)] == [
        ('分阶段', '报名截止', '2026-12-22T17:00'), ('分阶段', '作品提交截止', '2026-12-25T18:00'),
        ('更新公告', '报名截止', '2026-12-26T17:30'),
    ]


def test_reminders_and_followups_require_current_sources(client, monkeypatch):
    monkeypatch.setattr(main.deepseek, 'extract_reminder',
                        lambda _: {'intent': 'set', 'when': '下次', 'task': '整理实验笔记'})
    reminder = send(client, '下次提醒我整理实验笔记')[0].json()['reminderId']
    response, body = send(client, '我喜欢喝绿茶。')
    memory, = response.json()['created']
    assert [r['id'] for r in read(client)] == [reminder]
    client.put(f'/api/memories/{memory}/followup', json={'allowed': True}).raise_for_status()
    assert [r['id'] for r in read(client)] == [reminder, memory]
    assert client.get('/api/daily/study').json()['items'] == []
    client.post(f"/api/conversations/{body['conversation']}/trash").raise_for_status()
    client.post(f'/api/reminders/{reminder}/act', json={'action': 'done'}).raise_for_status()
    assert not read(client)


def test_target_completion_decision_and_sealed_letters(client):
    plan = '/api/planning/life'
    decision = {'id': 'd', 'title': '选课', 'choice': '人工智能', 'due': TODAY}
    client.put(plan + '/decisions', json=decision).raise_for_status()
    client.put(plan + '/capsules', json={'id': 'c', 'title': '保密标题', 'kind': 'letter',
                                        'body': '保密正文', 'due': TODAY}).raise_for_status()
    path = '/api/archive/life/trackers'
    client.post(path, json={'id': 't', 'name': '刷题', 'unit': '题', 'target': 3}).raise_for_status()
    result = read(client)
    assert {r['kind'] for r in result} == {'tracker', 'decision', 'capsule'}
    assert '保密' not in str(result) and '还没有记录' in str(result)
    client.put(plan + '/decisions', json={**decision, 'version': 1, 'result': '已选好'}).raise_for_status()
    client.post(plan + '/capsules/c/act', json={'action': 'seen', 'version': 1}).raise_for_status()
    client.post(path + '/t/entries', json={'id': 'e', 'day': TODAY, 'outcome': 'done', 'amount': 3}).raise_for_status()
    assert not read(client)


def test_online_opt_in_scope_and_closed_events(client, monkeypatch):
    path = PATH + '/campus'
    ask = {'topic': '竞赛', 'enabled': True}
    client.put('/api/knowledge/life/school', json={'name': '青原大学 学号12345678',
                                                  'url': 'https://www.qingyuan.edu.cn'}).raise_for_status()
    assert client.post(path, json=ask).status_code == 422
    client.put('/api/knowledge/life/school', json={'name': '青原大学', 'url': 'https://www.qingyuan.edu.cn/private'}).raise_for_status()
    assert client.post(path, json={'topic': '竞赛'}).status_code == 422
    assert client.post(path, json={**ask, 'enabled': False}).status_code == 403
    assert client.post(path, json={**ask, 'topic': '我的证书'}).status_code == 422
    upload(client, '云桥杯奖状', '云桥杯竞赛一等奖', kind='award')
    memory, = send(client, '我只看线上比赛。')[0].json()['created']

    def lookup(query):
        assert 'site:qingyuan.edu.cn' in query and '竞赛' in query
        assert all(term not in query for term in ('线上', '云桥', 'private', '奖状'))
        return [{'url': 'https://jwc.qingyuan.edu.cn/a', 'title': '线下赛事', 'content': '比赛形式：线下。'},
                {'url': 'https://jwc.qingyuan.edu.cn/b', 'title': '往届', 'content': '报名截止：2026年1月1日。'},
                {'url': 'https://jwc.qingyuan.edu.cn/c', 'title': '线上赛事', 'content': '比赛形式：线上。'},
                {'url': 'https://other.edu.cn/c', 'title': '其他学校', 'content': '其他学校的比赛'}]

    monkeypatch.setattr(main.web_search, 'search', lookup)
    result = client.post(path, json=ask).json()
    assert [item['title'] for item in result['items']] == ['线上赛事']
    assert [item['memoryId'] for item in result['omitted']] == [memory]
    assert client.post('/api/daily/study/campus', json=ask).status_code == 422

    def change_school(query):
        client.put('/api/knowledge/life/school', json={'name': '另一所大学'}).raise_for_status()
        return lookup(query)

    monkeypatch.setattr(main.web_search, 'search', change_school)
    assert client.post(path, json=ask).status_code == 409


def test_advice_omits_files_and_disallows_stale_inputs(client, monkeypatch):
    path = PATH + '/advice'
    assert client.post(path, json={'enabled': True}).status_code == 422
    item = upload(client, '新月杯', '不应发送的全文内容。报名截止：2026年12月16日13:00。')
    assert client.post(path, json={'enabled': False}).status_code == 403
    assert client.post(path, json={'enabled': 'true'}).status_code == 422

    def advise(messages, *, structured):
        assert not structured and '新月杯' in str(messages)
        assert '不应发送' not in str(messages) and item['id'] not in str(messages)
        return '先整理报名材料。', 'test'

    monkeypatch.setattr(main.deepseek, 'completion', advise)
    assert client.post(path, json={'enabled': True}).json() == {'text': '先整理报名材料。'}

    def delete_then_respond(messages, **kwargs):
        client.delete(f"/api/knowledge/life/files/{item['id']}?version=1").raise_for_status()
        return advise(messages, **kwargs)

    monkeypatch.setattr(main.deepseek, 'completion', delete_then_respond)
    assert client.post(path, json={'enabled': True}).status_code == 409
