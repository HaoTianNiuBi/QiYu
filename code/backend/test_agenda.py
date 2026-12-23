from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import agenda
import main
from test_memory import client


URL = '/api/planning/life/agenda'
OTHER = '/api/planning/study/agenda'
WEEK = '?week=2027-01-11'
FIXED = {'title': '实验课', 'start': '2027-01-11T09:00', 'duration': 90}
TASK = {'title': '核对竞赛条件', 'firstDay': '2027-01-11', 'deadline': '2027-01-12T12:00',
        'duration': 60, 'availableFrom': '08:00', 'availableUntil': '12:00'}


@pytest.fixture(autouse=True)
def freeze_time(monkeypatch):
    monkeypatch.setattr(agenda, '_now', lambda: datetime(2027, 1, 10, 8, 12))


def put(client, body=FIXED):
    reply = client.put(URL, json=body)
    reply.raise_for_status()
    return reply.json()


def test_suggest_respects_occupied_slots_and_racing_writers(client):
    fixed = put(client)
    preview = client.post(URL + '/preview', json=TASK).json()
    assert preview == [
        {'start': '2027-01-11T08:00', 'end': '2027-01-11T09:00'},
        {'start': '2027-01-11T10:30', 'end': '2027-01-11T11:30'},
        {'start': '2027-01-12T08:00', 'end': '2027-01-12T09:00'}]
    assert client.get(URL + WEEK).json() == [fixed]
    assert client.post(URL + '/preview', json={**TASK, 'duration': 120,
                                              'deadline': '2027-01-11T12:00'}).json() == []
    task = put(client, {**TASK, 'start': preview[0]['start']})
    put(client, {**FIXED, 'start': '2027-01-11T11:00'})
    assert client.put(URL, json={**TASK, 'start': preview[1]['start']}).status_code == 409
    assert client.post(URL + '/preview', json={**TASK, 'id': task['id'], 'version': 1}).json()[0] == preview[0]


def test_suggest_starts_in_future_and_rechecks_deadline(client, monkeypatch):
    monkeypatch.setattr(agenda, '_now', lambda: datetime(2027, 1, 11, 9, 2))
    proposed = client.post(URL + '/preview', json=TASK).json()
    assert proposed[0]['start'] == '2027-01-11T09:05'
    for start in ['2027-01-11T08:00', '2027-01-11T11:45', '2027-01-12T12:00']:
        assert client.put(URL, json={**TASK, 'start': start}).status_code == 409
    assert client.post(URL + '/preview', json={**TASK, 'deadline': '2027-01-11T09:01'}).status_code == 422


def test_last_minute_gap_and_same_day_alternatives(client, monkeypatch):
    monkeypatch.setattr(agenda, '_now', lambda: datetime(2027, 1, 11, 9, 2, 25))
    tight = client.post(URL + '/preview', json={**TASK, 'deadline': '2027-01-11T10:03'}).json()
    assert tight == [{'start': '2027-01-11T09:03', 'end': '2027-01-11T10:03'}]
    relaxed = {**TASK, 'availableUntil': '22:00', 'deadline': '2027-01-11T20:00'}
    preview = client.post(URL + '/preview', json=relaxed).json()
    assert [slot['start'][-5:] for slot in preview] == ['09:05', '13:30', '18:30']


@pytest.mark.parametrize('patch', [{'start': '2027-01-11T23:25'}, {'start': '2027-01-11T08'},
                                   {'title': '  '}, {'duration': 0}, {'duration': -5}, {'duration': 60.5}])
def test_malformed_input_is_rejected(client, patch):
    assert client.put(URL, json={**FIXED, **patch}).status_code == 422
    assert client.get(URL + WEEK).json() == []


def test_edit_complete_remove_and_wrong_version(client):
    fixed = put(client)
    identifier = '/' + fixed['id']
    updated = put(client, {**FIXED, 'id': fixed['id'], 'version': 1, 'title': '答辩'})
    assert updated['version'] == 2 and updated['title'] == '答辩'
    assert client.patch(URL + identifier, json={'version': 1, 'done': True}).status_code == 409
    assert client.patch(URL + identifier, json={'version': 2, 'done': True}).status_code == 200
    assert client.get(URL + WEEK).json() == [{**updated, 'done': True, 'version': 3}]
    assert client.delete(URL + identifier + '?version=1').status_code == 409
    assert client.delete(URL + identifier + '?version=3').status_code == 200
    assert client.get(URL + WEEK).json() == []
    assert client.put(URL, json={**FIXED, 'id': fixed['id'], 'version': 1}).status_code == 404


def test_agenda_is_scoped_and_erased_with_workspace(client):
    item = put(client)
    identifier = '/' + item['id']
    for path in [OTHER + WEEK, URL + '?week=2027-01-04', URL + '?week=2027-01-12']:
        assert client.get(path).json() == []
    assert client.patch(OTHER + identifier, json={'version': 1, 'done': True}).status_code == 404
    assert client.delete(OTHER + identifier + '?version=1').status_code == 404
    assert client.get('/api/data/export?library_id=life').json()['agenda'] == [item]
    assert client.get('/api/data/export?library_id=study').json()['agenda'] == []
    with TestClient(main.app) as other:
        assert other.get(URL + WEEK).status_code == 401
        other.post('/api/bootstrap').raise_for_status()
        other.put('/api/libraries', json={'id': 'life', 'name': 'life'}).raise_for_status()
        assert other.get(URL + WEEK).json() == []
        assert other.put(URL, json={**FIXED, 'id': item['id'], 'version': 1}).status_code == 404
        other_item = put(other)
        client.delete('/api/data/workspace').raise_for_status()
        assert other.get(URL + WEEK).json() == [other_item]
    with main.db() as conn:
        assert [row['id'] for row in conn.execute('SELECT id FROM agenda_items')] == [other_item['id']]
