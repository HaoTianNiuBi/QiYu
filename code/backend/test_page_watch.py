"""All pages, DNS records and clocks are local fixtures. No live requests."""
import gzip
import socket

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import main
import page_watch as watch
from test_memory import client


URL = '/api/planning/life/watches'
OTHER = '/api/planning/study/watches'
PAGE = 'https://www.example.edu.cn/notice?id=120'
ORIGINAL = '春晖杯\n报名截止 12 月 20 日\n答辩 12 月 30 日'
UPDATE = ORIGINAL.replace('20', '25')


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def prevent(*args):
        pytest.fail('No real domain lookup allowed')

    monkeypatch.setattr(socket, 'getaddrinfo', prevent)


@pytest.fixture
def source(monkeypatch):
    state = {'body': ORIGINAL, 'stamp': 1800000000000, 'calls': []}

    def fetch(url):
        state['calls'].append(url)
        if state.get('fail'):
            raise HTTPException(504, '读取网页超时，请稍后重试。')
        return '春晖杯通知', state['body']

    monkeypatch.setattr(watch, 'fetch_page', fetch)
    monkeypatch.setattr(watch, '_now', lambda: state['stamp'])
    return state


def create(client, **extra):
    result = client.post(URL, json={'url': PAGE, **extra})
    result.raise_for_status()
    return result.json()


def check(client, item, auto=False):
    result = client.post(URL + '/' + item['id'] + '/check', json={'version': item['version'], 'auto': auto})
    result.raise_for_status()
    return result.json()


def test_read_baseline_changes_only_after_acknowledgment(client, source):
    initial = create(client, url=PAGE + '#section')
    assert initial['url'] == PAGE and initial['title'] == '春晖杯通知'
    assert not initial['unread'] and initial['changedAt'] is None
    assert initial['before'] == initial['after'] == []
    assert client.post(URL, json={'url': PAGE}).status_code == 409
    assert client.post(URL, json={'url': PAGE, 'intervalHours': 5}).status_code == 422
    assert client.get(URL).json() == [initial]
    assert source['calls'] == [PAGE]
    source.update(body=UPDATE, stamp=source['stamp'] + 1)
    new = check(client, initial)
    assert new['unread'] and new['changedAt'] == source['stamp']
    assert new['before'] == ['报名截止 12 月 20 日'] and new['after'] == ['报名截止 12 月 25 日']
    source['body'] = UPDATE + '\n提交一段视频'
    newer = check(client, new)
    assert newer['before'] == new['before'] and newer['after'] == [*new['after'], '提交一段视频']
    same = check(client, newer)
    assert same['unread'] and same['changedAt'] == newer['changedAt']
    path = URL + '/' + same['id']
    assert client.patch(path, json={'version': newer['version'], 'acknowledge': True}).status_code == 409
    read = client.patch(path, json={'version': same['version'], 'acknowledge': True}).json()
    assert not read['unread'] and read['after'] == newer['after']
    source['body'] = UPDATE
    changed = check(client, read)
    assert changed['before'] == ['提交一段视频'] and not changed['after'] and changed['unread']
    source['body'] += '\n提交一段视频'
    reverted = check(client, changed)
    assert not reverted['unread'] and not reverted['after'] and not reverted['before']


def test_auto_requires_explicit_interval_and_elapsed_time(client, source):
    manual = create(client)
    path = URL + '/' + manual['id']
    assert client.post(path + '/check', json={'version': 1, 'auto': True}).status_code == 403
    scheduled = client.patch(path, json={'version': 1, 'intervalHours': 6}).json()
    source['stamp'] += 6 * 3600000 - 1
    assert check(client, scheduled, True) == scheduled
    assert client.get('/api/daily/life').json()['watches'][0]['intervalHours'] == 6
    assert source['calls'] == [PAGE]
    source['stamp'] += 1
    source['body'] = UPDATE
    new = check(client, scheduled, True)
    assert new['checkedAt'] == source['stamp'] and new['unread']
    assert client.post(path + '/check', json={'version': scheduled['version'], 'auto': True}).status_code == 409
    assert len(source['calls']) == 2
    assert client.patch(path, json={'version': new['version'], 'intervalHours': 0}).json()['intervalHours'] == 0


def test_frequency_edit_after_auto_check_preserves_unread_changes(client, source):
    item = create(client, intervalHours=6)
    path = URL + '/' + item['id']
    source.update(body=UPDATE, stamp=source['stamp'] + 6 * 3600000)
    changed = check(client, item, auto=True)
    assert changed['unread']
    draft = {'version': item['version'], 'intervalHours': 0}
    assert client.patch(path, json=draft).status_code == 409
    draft['expectedIntervalHours'] = 6
    assert client.patch(path, json={**draft, 'acknowledge': True}).status_code == 409
    assert client.patch(path, json={**draft, 'version': changed['version'] + 1}).status_code == 409
    saved = client.patch(path, json=draft)
    saved.raise_for_status()
    assert saved.json() == {**changed, 'intervalHours': 0, 'version': changed['version'] + 1}
    assert client.get(URL).json() == [saved.json()]
    assert client.post(path + '/check', json={'version': saved.json()['version'], 'auto': True}).status_code == 403
    assert len(source['calls']) == 2


def test_frequency_edit_does_not_overwrite_a_concurrent_frequency_change(client, source):
    item = create(client)
    path = URL + '/' + item['id']
    draft = {'version': item['version'], 'expectedIntervalHours': 0, 'intervalHours': 6}
    saved = client.patch(path, json={**draft, 'intervalHours': 24})
    saved.raise_for_status()
    assert client.patch(path, json=draft).status_code == 409
    assert client.get(URL).json() == [saved.json()]
    assert saved.json()['intervalHours'] == 24


def test_failed_checks_keep_last_readable_page_and_retry_on_next_interval(client, source):
    source['fail'] = True
    assert client.post(URL, json={'url': PAGE}).status_code == 504
    assert client.get(URL).json() == []
    source['fail'] = False
    original = create(client, intervalHours=24)
    source['body'] = UPDATE
    new = check(client, original)
    source.update(fail=True, stamp=source['stamp'] + 86400000)
    failed = check(client, new, True)
    assert failed['unread'] and '超时' in failed['error'] and failed['checkedAt'] == source['stamp']
    assert failed['after'] == new['after'] and failed['changedAt'] == new['changedAt']
    assert check(client, failed, True) == failed and len(source['calls']) == 4
    source['fail'] = False
    assert not check(client, failed)['error']


def test_per_library_and_workspace_export_and_removal(client, source):
    first = create(client, title=' 自定义标题 ')
    source['body'] = UPDATE
    item = check(client, first)
    path = '/' + item['id']
    assert client.get(OTHER).json() == [] and client.get('/api/daily/study').json()['watches'] == []
    assert client.post(OTHER + path + '/check', json={'version': 2}).status_code == 404
    assert client.patch(OTHER + path, json={'version': 2, 'acknowledge': True}).status_code == 404
    assert client.delete(OTHER + path + '?version=2').status_code == 404
    summary = client.get('/api/daily/life').json()['watches'][0]
    assert summary['title'] == '自定义标题' and summary['unread'] and 'url' not in summary and 'after' not in summary
    assert client.get('/api/data/export?library_id=life').json()['pageWatches'] == [
        {**item, 'previousText': ORIGINAL, 'currentText': UPDATE}]
    assert client.get('/api/data/export?library_id=study').json()['pageWatches'] == []
    assert len(source['calls']) == 2
    with TestClient(main.app) as other:
        other.post('/api/bootstrap').raise_for_status()
        other.put('/api/libraries', json={'id': 'life', 'name': 'life'}).raise_for_status()
        assert other.get(URL).json() == []
        assert other.post(URL + path + '/check', json={'version': 2}).status_code == 404
        keep = create(other)
        assert client.delete(URL + path + '?version=1').status_code == 409
        assert client.delete(URL + path + '?version=2').json() == {'ok': True}
        assert client.get(URL).json() == []
        create(client)
        client.delete('/api/data/workspace').raise_for_status()
        assert other.get(URL).json() == [keep]
    with main.db() as c:
        assert [r['id'] for r in c.execute('SELECT id FROM page_watches')] == [keep['id']]


def test_watch_updates_are_private_and_independent_of_daily_advice(client, source, monkeypatch):
    item = create(client, title='关注网页标题')
    client.post('/api/archive/life/trackers', json={
        'id': 'daily-test', 'name': '读书', 'unit': '分钟', 'target': 5,
    }).raise_for_status()

    def advice(messages, **kwargs):
        assert '读书' in str(messages)
        assert all(text not in str(messages) for text in ('关注网页标题', '春晖杯', 'example.edu.cn'))
        source['body'] = UPDATE
        assert check(client, item)['unread']
        return '先读五分钟。', 'test'

    monkeypatch.setattr(main.deepseek, 'completion', advice)
    response = client.post('/api/daily/life/advice', json={'enabled': True})
    assert response.json() == {'text': '先读五分钟。'}
    assert client.get('/api/daily/life').json()['watches'][0]['unread']


def test_check_never_writes_back_over_parallel_edits(client, source, monkeypatch):
    item = create(client, intervalHours=6)
    path = URL + '/' + item['id']

    def paused_during_load(url):
        assert client.post(path + '/check', json={'version': 1}).status_code == 409
        client.patch(path, json={'version': 1, 'intervalHours': 0}).raise_for_status()
        return '新标题', UPDATE

    monkeypatch.setattr(watch, 'fetch_page', paused_during_load)
    assert client.post(path + '/check', json={'version': 1}).status_code == 409
    assert client.get(URL).json() == [{**item, 'version': 2, 'intervalHours': 0}]


def test_new_workspace_cannot_receive_inflight_snapshot(client, source, monkeypatch):
    def reset(url):
        client.delete('/api/data/workspace').raise_for_status()
        client.put('/api/libraries', json={'id': 'life', 'name': 'life'}).raise_for_status()
        return '另一个空间', UPDATE

    monkeypatch.setattr(watch, 'fetch_page', reset)
    assert client.post(URL, json={'url': PAGE}).status_code == 409
    assert client.get(URL).json() == []


def test_network_and_credential_limits_before_first_contact(client, source):
    for address in ('file:///tmp/page', 'https://user:secret@example.org', 'http://localhost/',
                    'https://example.edu.cn:8000/x', 'http://127.0.0.1', 'http://[::1]', 'https://192.168.1.1/',
                    'https://example.edu.cn/login/abc', 'https://example.edu.cn/detail?key=secret',
                    PAGE + '&name=student', PAGE + '&token=secret', PAGE + '22222222222',
                    'https://example.edu.cn/u%40example.org', 'https://example.edu.cn/secret;sessionid=1234',
                    'https://example.edu.cn/#/news/123'):
        assert client.post(URL, json={'url': address}).status_code == 422, address
    assert not source['calls']


def _reply(content, mime='text/html', **headers):
    return httpx.Response(200, headers={'content-type': mime, **headers}, stream=httpx.ByteStream(content))


def _mock_web(monkeypatch, replies, addresses=('93.184.216.34',)):
    seen = []

    def dns(*args):
        return [(None, None, None, None, (ip, 0)) for ip in addresses]

    def send(request):
        seen.append(request)
        return replies.pop(0)

    real = httpx.AsyncClient
    monkeypatch.setattr(socket, 'getaddrinfo', dns)
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: real(transport=httpx.MockTransport(send), **kw))
    return seen


def test_pinned_address_server_identity_redirects_and_static_chinese(monkeypatch):
    html = ('<title>春晖杯</title><nav>导航栏</nav><article><p> 报名<span>截止</span>  12 月 20 日 </p>'
            '<script>alert(1)</script><p>答辩 12 月 30 日</p><footer>访问量 1</footer></article>')
    seen = _mock_web(monkeypatch, [
        httpx.Response(302, headers={'location': '/new', 'set-cookie': 'session=abc; Path=/'}),
        _reply(html.encode('gbk'), 'text/html;charset=gb2312')])
    assert watch.fetch_page(PAGE) == ('春晖杯', '报名截止 12 月 20 日\n答辩 12 月 30 日')
    assert len(seen) == 2 and seen[1].url.path == '/new'
    for req in seen:
        assert req.url.host == '93.184.216.34' and req.headers['host'] == 'www.example.edu.cn'
        assert req.extensions['sni_hostname'] == 'www.example.edu.cn'
        assert not {'cookie', 'authorization', 'referer'}.intersection(req.headers)


def test_rejects_mixed_dns_records_and_redirect_to_private_address(monkeypatch):
    seen = _mock_web(monkeypatch, [], ['93.184.216.34', '127.0.0.1'])
    with pytest.raises(HTTPException, match='公网'):
        watch.fetch_page(PAGE)
    assert not seen
    for ip in ('10.0.0.5', '169.254.169.254', '::1', 'fe80::1', '::ffff:127.0.0.1', '224.0.0.1', 'fc00::1'):
        assert not watch._public(ip)


def test_dns_is_checked_again_after_same_site_redirect(monkeypatch):
    seen = _mock_web(monkeypatch, [httpx.Response(302, headers={'location': '/new'})])
    answers = iter(['93.184.216.34', '127.0.0.1'])
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *args: [(None, None, None, None, (next(answers), 0))])
    with pytest.raises(HTTPException, match='公网'):
        watch.fetch_page(PAGE)
    assert len(seen) == 1


def test_gzip_requires_complete_limited_output(monkeypatch):
    body = gzip.compress(ORIGINAL.encode())
    oversized = gzip.compress(b'a' * (watch.MAX_BYTES + 1))
    replies = [_reply(data, 'text/plain', **{'content-encoding': 'gzip'})
               for data in (body, body[:-3], oversized, b'bad')]
    _mock_web(monkeypatch, replies)
    assert watch.fetch_page(PAGE) == ('', ORIGINAL)
    for _ in range(3):
        with pytest.raises(HTTPException):
            watch.fetch_page(PAGE)


def test_redirect_validation_and_read_limits(monkeypatch):
    replies = [httpx.Response(302, headers={'location': x}) for x in
               ['http://127.0.0.1/', 'https://another.edu.cn/', '/path?token=abc', 'http://www.example.edu.cn']]
    replies.extend([_reply(b'a' * (watch.MAX_BYTES + 1)), _reply(b'not a page', 'application/pdf'),
                    _reply(b'<script>dynamic()</script>'), _reply(b'<input type="password">'),
                    _reply(b'a' * 60001), _reply(b'abc', **{'content-length': '10'})])
    total = len(replies)
    seen = _mock_web(monkeypatch, replies)
    for _ in range(total):
        with pytest.raises(HTTPException):
            watch.fetch_page(PAGE)
    assert len(seen) == total


def test_repeated_links_do_not_hide_deadline_change(client, source):
    links = ['查看详情'] * 200
    old = ['报名暂时关闭', '作品提交截止：12月20日']
    new = ['报名重新开放', '作品提交截止：12月25日']
    source['body'] = '\n'.join([old[0], *links, old[1]])
    item = create(client)
    source['body'] = '\n'.join([new[0], *links, new[1]])
    updated = check(client, item)
    assert (updated['before'], updated['after'], updated['truncated']) == (old, new, False)
    assert client.get(URL).json() == [updated]


def test_repeated_rows_preserve_insertions_deletions_and_real_count_changes():
    links = ['查看详情', '返回列表'] * 120
    old = '\n'.join(['旧版说明', *links, '作品提交截止：12月20日'])
    new = '\n'.join(['报名重新开放', '请提交报名表', *links, '作品提交截止：12月25日'])
    removed = ['旧版说明', '作品提交截止：12月20日']
    added = ['报名重新开放', '请提交报名表', '作品提交截止：12月25日']
    assert watch._difference(old, new) == (removed, added, False)
    assert watch._difference(new, old) == (added, removed, False)
    extra = new.replace('作品提交截止', '查看详情\n作品提交截止')
    assert watch._difference(old, extra) == (removed, [*added[:2], '查看详情', added[-1]], False)


def test_long_diffs_are_bounded_but_export_is_complete(client, source):
    item = create(client)
    source['body'] = '\n'.join(str(i) + ('字' * 300) for i in range(24))
    updated = check(client, item)
    assert updated['truncated'] and len(updated['after']) == 12 and len(updated['after'][0]) == 281
    assert client.get('/api/data/export?library_id=life').json()['pageWatches'][0]['currentText'] == source['body']
    old = '公告' * 250 + '截止 12 月 20 日' + '要求' * 150
    before, after, truncated = watch._difference(old, old.replace('20', '25'))
    assert truncated and '截止 12 月 20 日' in before[0] and '截止 12 月 25 日' in after[0]
