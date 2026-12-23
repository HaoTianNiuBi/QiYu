from fastapi.testclient import TestClient

import main
from test_knowledge_workspace import upload
from test_memory import action, client, rows, send


def graph(client, bid='life'):
    response = client.get(f'/api/knowledge/{bid}/graph')
    response.raise_for_status()
    assert 'no-store' in response.headers['cache-control']
    return response.json()


def test_graph_follows_source_changes_and_scope(client):
    turn, payload = send(client, '我计划参加云桥杯编程竞赛。')
    turn.raise_for_status()
    memory, = rows(client)
    school = {'name': '青原大学', 'url': 'https://www.qingyuan.edu.cn'}
    client.put('/api/knowledge/life/school', json=school).raise_for_status()
    doc = upload(client, '云桥杯报名', '青原大学云桥杯编程竞赛。')
    upload(client, '其他资料', '云桥杯', bid='study')
    data = graph(client)
    assert {node['id'] for node in data['nodes']} == {doc['id'], memory['id'], 'life'}
    reasons = {edge['reason'] for edge in data['edges']}
    assert reasons == {'都提到“青原大学”', '都提到“云桥杯编程竞赛”'}
    assert len(graph(client, 'study')['nodes']) == 1
    with TestClient(main.app) as other:
        assert other.get('/api/knowledge/life/graph').status_code == 401
        other.post('/api/bootstrap').raise_for_status()
        assert other.get('/api/knowledge/life/graph').status_code == 404
        other.put('/api/libraries', json={'id': 'life', 'name': '另一个空间'}).raise_for_status()
        assert graph(other)['nodes'] == []

    action(client, memory, 'edit', '我计划学做面包').raise_for_status()
    assert len(graph(client)['edges']) == 1
    client.post(f"/api/conversations/{payload['conversation']}/trash").raise_for_status()
    assert len(graph(client)['nodes']) == 2
    path = f"/api/knowledge/life/files/{doc['id']}"
    client.put(path, json={'version': 1, 'title': '星河赛', 'kind': 'notice', 'text': '行为艺术'}).raise_for_status()
    assert graph(client)['edges'] == []
    client.delete(path, params={'version': 2}).raise_for_status()
    assert [node['kind'] for node in graph(client)['nodes']] == ['school']


def test_graph_skips_unconfirmed_or_private_sources(client):
    send(client, '我计划参加云桥杯。')[0].raise_for_status()
    upload(client, '云桥杯', '学号 000000\n公开赛\n月薪 9000\n这行没有隐私')
    upload(client, '密码保管', '星河赛')
    upload(client, '被截断的材料', '云桥杯' * 20001)
    action(client, rows(client)[0], 'reject').raise_for_status()
    data = graph(client)
    item, = data['nodes']
    assert item['excerpt'] == '公开赛\n这行没有隐私'
    assert data['edges'] == []


def test_graph_same_message_and_english_topic(client):
    send(client, '我喜欢喝红茶。我计划学习STM32编程。')[0].raise_for_status()
    upload(client, '接线图', 'stm32 设计说明')
    data = graph(client)
    assert len(data['nodes']) == 3
    assert {edge['reason'] for edge in data['edges']} == {'出自同一条消息', '都提到“stm32”'}


def test_graph_applies_updated_permissions_and_expiry(client):
    send(client, '我计划学习钢琴。')[0].raise_for_status()
    upload(client, '示例', '我最近失眠')
    assert len(graph(client)['nodes']) == 1
    client.put('/api/permissions', json={'health': True, 'finance': False, 'relationship': False}).raise_for_status()
    assert len(graph(client)['nodes']) == 2
    client.put('/api/permissions', json={'health': False, 'finance': False, 'relationship': False}).raise_for_status()
    with main.db() as c:
        c.execute('UPDATE memories SET expires=0')
    assert graph(client)['nodes'] == []
