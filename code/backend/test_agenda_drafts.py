"""Local fixtures for source-bound agenda drafts. These tests need no network."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import agenda
import main
import page_watch
from test_agenda import URL, OTHER, WEEK, TASK
from test_knowledge_workspace import upload
from test_memory import client


DRAFTS = URL + '/drafts'
WATCHES = '/api/planning/life/watches'


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(agenda, '_now', lambda: datetime(2027, 1, 10, 8, 12))
    monkeypatch.setattr(main.deepseek, 'completion', lambda *_: pytest.fail('unexpected model call'))
    monkeypatch.setattr(page_watch, 'fetch_page', lambda *_: pytest.fail('unexpected web request'))


def selected(client, quote, *, prefix='', title='青禾杯'):
    file = upload(client, title, prefix + quote)
    return {'kind': 'file', 'id': file['id'], 'version': file['version'], 'quote': quote,
            'offset': len(prefix.encode('utf-16-le')) // 2}


def drafts(client, source):
    response = client.post(DRAFTS, json=source)
    response.raise_for_status()
    assert 'no-store' in response.headers['Cache-Control']
    return response.json()


def assert_rejected(client, source, status, path=URL):
    payload = {**TASK, 'source': source}
    assert client.post(path + '/drafts', json=source).status_code == status
    assert client.post(path + '/preview', json=payload).status_code == status
    assert client.put(path, json={**payload, 'start': '2027-01-11T08:00'}).status_code == status
    assert client.get(path + WEEK).json() == []


def test_selected_comparison_excerpt_is_the_only_draft_source(client):
    text = '🍃 校内通知\n请于2027年3月10日前完成报名并提交报名表。作品上传截止：2027年3月25日。'
    first = upload(client, '青禾杯', text)
    second = upload(client, '云桥杯', '报名截止：2027年1月22日。')
    files = [{'id': f['id'], 'version': f['version']} for f in (first, second)]
    response = client.post('/api/knowledge/life/compare', json={
        'files': files, 'fields': ['报名截止', '提交截止']})
    response.raise_for_status()
    state = client.get('/api/data/state').json()
    for row, stage, date in zip(response.json()['rows'], ('报名', '作品提交'), ('10', '25')):
        cell = row['cells'][0]
        source = dict(files[0], kind='file', quote=cell['quote'], offset=cell['offset'])
        assert drafts(client, source) == [{'title': stage + ' · 青禾杯', 'label': stage + '截止',
                                           'quote': cell['quote'], 'dueDay': '2027-03-' + date}]
        assert_rejected(client, dict(source, offset=cell['offset'] - 1), 409)
        assert_rejected(client, dict(source, quote='报名截止：2027年1月22日。'), 409)
    assert client.get('/api/data/state').json() == state


def test_dates_are_grouped_by_stage_and_preserve_the_original(client):
    quote = '报名时间：2027年3月1日至3月10日，初赛作品提交截止：2027年3月20日下午5点30分。'
    registration, submission = drafts(client, selected(client, quote))
    assert registration['label'] == '报名截止' and registration['dueDay'] == '2027-03-10'
    assert 'deadline' not in registration
    assert submission['label'] == '作品提交截止' and submission['deadline'] == '2027-03-20T17:30'
    assert submission['quote'] == registration['quote'] == quote
    quote = '作品提交截止：\n2027 年 1 月 11 日 24:00'
    midnight, = drafts(client, selected(client, quote))
    assert midnight['deadline'] == '2027-01-12T00:00' and midnight['quote'] == quote


def test_inline_correction_is_not_an_additional_or_outdated_deadline(client):
    quote = ('原定报名截止：2027年3月10日，现延期至2027年3月25日。'
             '作品提交截止从2027年3月28日改为2027年4月2日。')
    rows = drafts(client, selected(client, quote))
    assert [(d['label'], d['dueDay']) for d in rows] == [
        ('报名截止', '2027-03-25'), ('作品提交截止', '2027-04-02')]
    assert all(d['quote'] == quote for d in rows)
    quote = '报名截止：2027年3月10日，作品提交延期至2027年3月25日。'
    assert [d['dueDay'] for d in drafts(client, selected(client, quote))] == ['2027-03-10', '2027-03-25']


def test_uncertain_expired_and_non_deadline_dates_do_not_create_drafts(client):
    quote = ('预计于2027年3月3日前完成报名。报名开始时间改为2027年3月4日。报名截止时间待定。'
             '报名截止：2027年2月29日。报名截止：2月30日。报名截止：2027年1月11日25:00。'
             '报名截止：2027年3月11日 12:。'
             '作品截止：2027年1月10日08:12。作品截止：2027年1月9日。'
             '报名开始时间延长至12月23日。请于2027年1月21日前公布报名结果。')
    source = selected(client, quote)
    assert drafts(client, source) == []
    assert client.post(URL + '/preview', json={**TASK, 'source': source}).status_code == 409


def test_edit_or_revoke_between_preview_and_save_cannot_reuse_the_draft(client):
    access = {'health': True, 'finance': False, 'relationship': False}
    client.put('/api/permissions', json=access).raise_for_status()
    source = selected(client, '报名截止：2027年1月12日12:00。', prefix='健康证明。')
    draft, = drafts(client, source)
    body = {**TASK, 'title': draft['title'], 'source': source}
    preview = client.post(URL + '/preview', json=body)
    preview.raise_for_status()
    assert client.get(URL + WEEK).json() == []
    client.put('/api/permissions', json={**access, 'health': False}).raise_for_status()
    assert_rejected(client, source, 403)
    client.put('/api/permissions', json=access).raise_for_status()
    path = '/api/knowledge/life/files/' + source['id']
    client.put(path, json={'title': '新版', 'kind': 'notice', 'version': 1, 'text': source['quote']}).raise_for_status()
    assert_rejected(client, source, 409)
    client.delete(path + '?version=2').raise_for_status()
    assert_rejected(client, source, 404)
    assert_rejected(client, selected(client, source['quote'], prefix='学 号 1234。'), 403)


def test_file_ownership_and_saved_item_independence(client):
    source = selected(client, '报名截止：2027年1月12日12:00。')
    assert_rejected(client, source, 404, OTHER)
    with TestClient(main.app) as other:
        other.post('/api/bootstrap').raise_for_status()
        other.put('/api/libraries', json={'id': 'life', 'name': 'life'}).raise_for_status()
        assert_rejected(other, source, 404)
    draft, = drafts(client, source)
    body = {**TASK, 'title': draft['title'], 'source': source}
    preview = client.post(URL + '/preview', json=body).json()
    saved = client.put(URL, json={**body, 'start': preview[0]['start']})
    saved.raise_for_status()
    assert 'source' not in saved.json() and 'quote' not in saved.json()
    client.delete('/api/knowledge/life/files/' + source['id'] + '?version=1').raise_for_status()
    assert client.get(URL + WEEK).json() == [saved.json()]
    assert client.get('/api/data/export?library_id=life').json()['agenda'] == [saved.json()]


def test_watch_uses_only_changed_new_lines_and_preserves_unread(client, monkeypatch):
    common = '作品提交截止：2027年1月20日。'
    changed = '报名时间延长至 12 月 26 日 17:00。'
    pages = iter(['报名截止：2027年1月12日。\n' + common, changed + '\n' + common, common])
    monkeypatch.setattr(page_watch, 'fetch_page', lambda _: ('青禾杯', next(pages)))
    item = client.post(WATCHES, json={'url': 'https://www.example.edu.cn/news'}).json()
    source = {'kind': 'watch', 'id': item['id'], 'version': 1}
    assert not drafts(client, source)
    path = WATCHES + '/' + item['id'] + '/check'
    client.post(path, json={'version': 1}).raise_for_status()
    source['version'] = 2
    assert_rejected(client, source, 404, OTHER)
    assert drafts(client, source) == [
        {'title': '报名 · 青禾杯', 'label': '报名截止', 'quote': changed, 'monthDay': '12月26日', 'time': '17:00'}]
    assert client.get(WATCHES).json()[0]['unread']
    client.post(URL + '/preview', json={**TASK, 'source': source}).raise_for_status()
    client.post(path, json={'version': 2}).raise_for_status()
    assert_rejected(client, source, 409)
    assert not drafts(client, dict(source, version=3))


def test_source_expiry_after_preview_rejected_even_if_personal_deadline_is_edited(client, monkeypatch):
    source = selected(client, '报名截止：2027年1月11日12:00。')
    body = {**TASK, 'source': source}
    assert client.post(URL + '/preview', json=body).is_success
    monkeypatch.setattr(agenda, '_now', lambda: datetime(2027, 1, 11, 12, 0))
    assert not drafts(client, source)
    assert client.put(URL, json={**body, 'start': '2027-01-12T08:00'}).status_code == 409
    assert client.get(URL + WEEK).json() == []


def test_another_deadline_cannot_keep_the_selected_deadline_alive(client, monkeypatch):
    source = selected(client, '报名截止：2027年1月11日12:00。作品提交截止：2027年1月14日。')
    first, second = drafts(client, source)
    body = {**TASK, 'source': {**source, 'originalDue': first['deadline']}}
    assert client.post(URL + '/preview', json=body).is_success
    monkeypatch.setattr(agenda, '_now', lambda: datetime(2027, 1, 11, 12, 0))
    assert drafts(client, source) == [second]
    assert client.post(URL + '/preview', json=body).status_code == 409
    assert client.put(URL, json={**body, 'start': '2027-01-12T08:00'}).status_code == 409
    assert client.get(URL + WEEK).json() == []


def test_same_line_yearless_deadlines_retain_day_and_phase_without_guessing_year(client):
    line = '初赛作品提交截止：3月27日，复赛作品提交截止：3月29日。'
    options = drafts(client, selected(client, line))
    assert [(x['phase'], x['monthDay']) for x in options] == [('初赛', '3月27日'), ('复赛', '3月29日')]
    assert all(x['quote'] == line and 'deadline' not in x and 'dueDay' not in x for x in options)
    line = '报名截止：3月27日17:00，作品提交截止：3月29日18:00。'
    options = drafts(client, selected(client, line))
    assert [(x['label'], x['monthDay'], x['time']) for x in options] == [
        ('报名截止', '3月27日', '17:00'), ('作品提交截止', '3月29日', '18:00')]


def test_draft_revisions_half_hours_and_flattened_rows(client):
    for change in ['调整至', '变更至', '延期至']:
        text = f'报名截止：2027年3月18日17:00（北京时间），现{change}2027年3月20日（周六）下午5点半。'
        item, = drafts(client, selected(client, text))
        assert item['deadline'] == '2027-03-20T17:30' and item['quote'] == text
    text = '报名截止：2027年3月22日 作品上传截止：2027年3月25日中午12点半。'
    a, b = drafts(client, selected(client, text))
    assert a['dueDay'] == '2027-03-22' and b['deadline'] == '2027-03-25T12:30'


def test_watch_does_not_offer_a_dead_schedule_button(client, monkeypatch):
    pages = iter(['旧通知', '报名系统将在2099年1月29日前开放。', '报名截止：2020年1月20日。',
                  '作品上传截止：2099年3月30日。', '通知' * 200 + '作品提交截止：2099年4月5日。'])
    monkeypatch.setattr(page_watch, 'fetch_page', lambda _: ('明月杯', next(pages)))
    item = client.post(WATCHES, json={'url': 'https://www.example.edu.cn/notice'}).json()
    for expected in (False, False, True, False):
        item = client.post(WATCHES + '/' + item['id'] + '/check', json={'version': item['version']}).json()
        assert item['canSchedule'] is expected
        source = {'kind': 'watch', 'id': item['id'], 'version': item['version']}
        assert bool(drafts(client, source)) is expected
