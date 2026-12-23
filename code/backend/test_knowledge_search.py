import base64

import pytest
from fastapi.testclient import TestClient

import knowledge
import main
from test_attachment_coverage import sample
from test_knowledge_workspace import upload
from test_memory import client


PATH = '/api/knowledge/life/search'


def search(client, query, **options):
    response = client.post(PATH, json={'query': query, **options})
    response.raise_for_status()
    assert 'no-store' in response.headers['cache-control']
    return response.json()['items']


def js_slice(text, start, length):
    return text.encode('utf-16-le')[2 * start:2 * (start + length)].decode('utf-16-le')


def test_literal_matches_prioritize_names_and_apply_filters(client, monkeypatch):
    monkeypatch.setattr(main.deepseek, 'completion', lambda *_: pytest.fail('unexpected model call'))
    first = upload(client, '🏅 Ｃ ++ 获奖', '金奖', kind='award')
    second = upload(client, '竞赛', '支持 C++ 和 C++17')
    third = upload(client, '资料', '🪴 Ｃ＋＋语言', kind='other')
    before = client.get('/api/data/state').json()
    title, newer, older = search(client, '  c++ ', kind=None)
    assert [item['id'] for item in (title, newer, older)] == [first['id'], third['id'], second['id']]
    assert title['hit'] is None and title['count'] == 0
    assert js_slice(first['title'], *title['titleMatch']) == 'Ｃ ++'
    assert js_slice(first['filename'], *title['filenameMatch']) == 'Ｃ ++'
    assert newer['count'] == 1 and older['count'] == 2
    assert search(client, 'Ｃ＋＋', kind='notice') == [older]
    assert search(client, 'C++', fileId=first['id'], index=1) == []
    assert search(client, 'C++', fileId=second['id'], index=2) == []
    assert search(client, '.*') == []
    assert search(client, '%') == []
    assert before == client.get('/api/data/state').json()


def test_preserve_crlf_ocr_and_utf16_positions_for_each_occurrence(client):
    text = '📎 说明\r\n🪴 支持 Ｉ ＣＴ 与 ICT。注意：ＩＣＴ材料单独提交。\r\n班级：其他'
    item = upload(client, '课程', text)
    previous = -1
    for index, expected in enumerate(['Ｉ ＣＴ', 'ICT', 'ＩＣＴ']):
        match, = search(client, 'ict', fileId=item['id'], index=index)
        assert match['count'] == 3
        hit = match['hit']
        assert hit['page'] is None and not hit['canSchedule']
        assert js_slice(hit['quote'], hit['start'], hit['length']) == expected
        assert js_slice(text, hit['offset'] + hit['start'], hit['length']) == expected
        assert hit['offset'] + hit['start'] > previous
        previous = hit['offset'] + hit['start']
        assert '班级' not in hit['quote']


def test_pdf_contains_scanned_and_mixed_pages(client, monkeypatch):
    scans = iter(['报名截止：2097年4月22日。', '作品提交截 止：2097年5月4日 13:00。'])
    monkeypatch.setattr(knowledge, '_image', lambda *_: next(scans))
    response = client.post('/api/knowledge/life/files', json={
        'filename': '通知.pdf', 'kind': 'notice', 'content': base64.b64encode(sample('image', 'mixed')).decode(),
    })
    response.raise_for_status()
    identifier = response.json()['id']
    first, = search(client, '截止')
    second, = search(client, '截止', fileId=identifier, index=1)
    mixed, = search(client, 'title2')
    assert first['count'] == second['count'] == 2
    assert first['hit']['page'] == 1 and first['hit']['canSchedule']
    assert second['hit']['page'] == mixed['hit']['page'] == 2
    assert '截 止' in second['hit']['quote']
    assert search(client, '【第') == []


def test_selected_deadline_uses_the_same_verified_source(client):
    text = '🌱 报名截止：2097年4月1日。现调整至2097年4月5日17:00，作品提交截止：2097年4月8日。'
    item = upload(client, '新芽', text)
    for index, expected in enumerate(('2097-04-05', '2097-04-08')):
        match, = search(client, '截止', fileId=item['id'], index=index)
        hit = match['hit']
        assert hit['canSchedule']
        source = {'kind': 'file', 'id': item['id'], 'version': match['version'],
                  'offset': hit['offset'], 'quote': hit['quote']}
        response = client.post('/api/planning/life/agenda/drafts', json=source)
        response.raise_for_status()
        draft, = response.json()
        assert draft['dueDay'] == expected
    upload(client, '过期', '报名截止：2019年1月2日。报名开放日期：2097年3月1日。')
    assert not search(client, '2019')[0]['hit']['canSchedule']
    assert not search(client, '开放')[0]['hit']['canSchedule']


def test_long_window_never_schedules_truncated_excerpt(client):
    item = upload(client, '手册', '叶' * 59000 + '报名截止：2097年6月8日。')
    hit = search(client, '报名截止')[0]['hit']
    assert hit['offset'] > 58_000 and len(hit['quote']) <= 240
    assert not hit['canSchedule']
    last, = search(client, '叶叶', fileId=item['id'], index=29499)
    assert last['count'] == 29500
    assert last['hit']['offset'] + last['hit']['start'] == 58998


def test_date_on_following_line_excludes_hidden_values_and_page_breaks(client):
    text = ('报名截止：\r\n2097年4月6日。\r\n视频提交截止：\n2097年4月8日，附学号。\n'
            '作品截止：\n【第 2 页】\n2097年4月9日。')
    upload(client, '校赛', text)
    first = search(client, '截止')[0]['hit']
    assert first['canSchedule'] and first['quote'] == '报名截止：\r\n2097年4月6日。'
    assert search(client, '4月6日')[0]['hit']['quote'] == first['quote']
    assert search(client, '截止', index=1)[0]['hit']['quote'] == '视频提交截止：'
    assert search(client, '截止', index=2)[0]['hit']['quote'] == '作品截止：'


def test_privacy_checks_cover_entire_line_and_permission_revocation(client):
    upload(client, '公开', '查找。\n查找：健康证明\n查找：财 务说明\n查找：user＠example.org\n'
                         '查找：' + '木' * 500 + ' 学 号 1234\n查找：电 话 号 码 123')
    upload(client, '证书编号1234', '查找：隐藏')
    result, = search(client, '查找')
    assert result['count'] == 1 and result['hit']['quote'] == '查找。'
    access = {'health': True, 'finance': False, 'relationship': False}
    client.put('/api/permissions', json=access).raise_for_status()
    match, = search(client, '查找', index=1)
    assert match['count'] == 2 and match['hit']['quote'] == '查找：健康证明'
    client.put('/api/permissions', json=dict(access, health=False)).raise_for_status()
    assert search(client, '查找', fileId=match['id'], index=1) == []
    assert search(client, '健康') == []


def test_permission_changes_invalidate_prior_results_in_other_tabs(client):
    def revision():
        return client.get('/api/data/state').json()['revision']

    access = {'health': True, 'finance': False, 'relationship': False}
    before = revision()
    client.put('/api/permissions', json=access).raise_for_status()
    granted = revision()
    assert granted > before
    client.put('/api/permissions', json=access).raise_for_status()
    assert revision() == granted
    client.put('/api/permissions', json=dict(access, health=False)).raise_for_status()
    assert revision() > granted


def test_unreviewed_text_and_stale_file_references(client):
    item = upload(client, '旧文件', '正文' * 31000)
    assert item['status'] == 'partial' and search(client, '正文') == []
    assert search(client, '旧文件')[0]['count'] == 0
    path = f"/api/knowledge/life/files/{item['id']}"
    client.put(path, json={'title': '新标题', 'kind': 'notice', 'text': '新正文',
                           'version': 1, 'confirmed': True}).raise_for_status()
    original, = search(client, '旧文件')
    assert original['filenameMatch'] == [0, 3] and original['titleMatch'] is None
    assert search(client, '新正文')[0]['version'] == 2
    client.put(path, json={'title': '新标题', 'kind': 'notice', 'text': '已更新', 'version': 2}).raise_for_status()
    assert search(client, '新正文') == []
    client.delete(path + '?version=3').raise_for_status()
    assert search(client, '已更新', fileId=item['id']) == []


def test_workspace_library_and_input_boundaries(client):
    item = upload(client, '文档', '卡片')
    other = upload(client, '另一份文档', '卡片', bid='study')
    assert search(client, '卡片', fileId=other['id']) == []
    assert client.post(PATH, json={'query': '卡片'}, headers={'X-Qiyu-Workspace': 'mismatch'}).status_code == 409
    assert client.post(PATH.replace('life', 'unavailable'), json={'query': '卡片'}).status_code == 404
    with TestClient(main.app) as stranger:
        assert stranger.post(PATH, json={'query': '卡片'}).status_code == 401
        stranger.post('/api/bootstrap').raise_for_status()
        stranger.put('/api/libraries', json={'id': 'life', 'name': '其他空间'}).raise_for_status()
        assert search(stranger, '卡片') == []
        assert search(stranger, '卡片', fileId=item['id']) == []
    for invalid in ({'query': '　 '}, {'query': '\x1c'}, {'query': 'x' * 81}, {'index': -1}, {'index': True},
                    {'kind': 'unknown'}, {'fileId': ''}, {'useModel': True}):
        assert client.post(PATH, json={'query': '卡片', **invalid}).status_code == 422
