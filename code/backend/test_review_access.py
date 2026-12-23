"""Public access tests use temporary databases, artwork and accounts."""
import json
import secrets

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

import main
import review_access as review


ORIGIN = 'https://review.test'
FORM = {'username': 'visitor', 'password': 'fictional-qa'}


@pytest.fixture(scope='module')
def account(tmp_path_factory):
    path = tmp_path_factory.mktemp('review') / 'account.json'
    salt = secrets.token_bytes(16)
    digest = review.verifier(FORM['username'], FORM['password'], salt)
    path.write_text(json.dumps({'format': 1, 'salt': salt.hex(), 'digest': digest.hex()}), 'utf8')
    return path


@pytest.fixture
def site(tmp_path, monkeypatch, account):
    monkeypatch.setattr(main, 'DB', tmp_path / 'app.db')
    monkeypatch.setenv('QIYU_ORIGIN', ORIGIN)
    monkeypatch.setenv('QIYU_KEY_MODE', 'environment')
    (tmp_path / 'index.html').write_text('<html><head></head><body>inside</body></html>', 'utf8')
    (tmp_path / 'assets/scene').mkdir(parents=True)
    (tmp_path / 'assets/app.js').write_text('test application', 'utf8')
    for path in ('assets/qiyu-logo.png', 'assets/scene/archive-branch-warm.png'):
        Image.new('RGB', (4, 4)).save(tmp_path / path)
    now = [0.0]
    app = review.ReviewGate(main.app, ORIGIN, account, tmp_path, clock=lambda: now[0])
    with TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}, follow_redirects=False) as client:
        yield client, now


def login(client):
    response = client.post('/auth/login', data=FORM)
    assert response.status_code == 303
    cookie = response.headers['set-cookie']
    assert all(s in cookie for s in ('Secure', 'HttpOnly', 'Path=/', 'SameSite=lax'))
    return client.cookies.get(review.COOKIE)


def test_only_login_page_before_authentication(site):
    client, _ = site
    for path in ('/', '/index.html'):
        response = client.get(path)
        assert 'name="password"' in response.text and 'inside' not in response.text
        assert FORM['username'] not in response.text and FORM['password'] not in response.text
        assert 'no-store' in response.headers['cache-control']
        assert response.headers['x-frame-options'] == 'DENY'
    assert client.get('/auth/leaf.webp').headers['content-type'] == 'image/webp'
    for path in ('/api/health', '/api/knowledge/life', '/api/knowledge/life/files/demo/download',
                 '/api/model', '/assets/app.js', '/auth/session', '/openapi.json', '/docs'):
        assert client.get(path).status_code == 401
    for path in ('/api/bootstrap', '/api/model/test', '/api/turn/stream', '/api/knowledge/life/search'):
        assert client.post(path).status_code == 401
    assert client.delete('/api/data/workspace').status_code == 401


def test_protected_release_assets_and_downloads(site):
    client, _ = site
    login(client)
    assert client.get('/assets/app.js').text == 'test application'
    image = client.get('/assets/qiyu-logo.png', headers={'Accept': 'image/webp'})
    assert image.headers['content-type'] == 'image/webp'
    assert client.get('/assets/absent.js').status_code == 404
    client.post('/auth/logout')
    assert client.get('/assets/qiyu-logo.png').status_code == 401


def test_logout_revokes_server_access_even_with_workspace_cookie(site):
    client, _ = site
    token = login(client)
    assert 'qiyu-review' in client.get('/').text
    assert client.post('/api/bootstrap').status_code == 200
    assert client.get('/api/model').json()['keyEditable'] is False
    assert client.put('/api/model/key', json={'apiKey': 'test-fake-only'}).status_code == 403
    assert client.get('/docs').status_code == 404
    assert client.post('/auth/logout').status_code == 204
    assert client.get('/api/model', headers={'cookie': f'{review.COOKIE}={token}'}).status_code == 401
    assert 'inside' not in client.get('/').text


def test_expiry_rotation_and_browser_separation(site):
    client, clock = site
    old = login(client)
    first = client.post('/api/bootstrap').json()['workspace']
    assert old != login(client)
    assert client.get('/auth/session', headers={'cookie': f'{review.COOKIE}={old}'}).status_code == 401
    assert client.post('/api/bootstrap').json()['workspace'] == first
    client.cookies.clear()
    login(client)
    assert client.post('/api/bootstrap').json()['workspace'] != first
    clock[0] += review.LIFETIME + 1
    assert client.get('/api/model').status_code == 401


def test_login_limits_and_origin(site, monkeypatch):
    client, clock = site
    assert client.post('/auth/login', data=FORM, headers={'origin': 'https://other.test'}).status_code == 403
    assert client.get('/', headers={'host': 'other.test'}).status_code == 421
    assert client.get('/', headers={'X-Forwarded-Proto': 'http'}).status_code == 308
    assert client.post('/auth/login', data=FORM, headers={'X-Forwarded-Proto': 'http'}).status_code == 403
    assert client.post('/auth/login', data={'name': 'x' * 2300}).status_code == 413
    assert client.post('/auth/login', json=FORM).status_code == 415
    wrong = dict(FORM, username='other')
    assert client.post('/auth/login', data=wrong).status_code == 401
    with monkeypatch.context() as patch:
        patch.setattr(review, 'verifier', lambda *_: b'wrong')
        for _ in range(5):
            assert client.post('/auth/login', data=FORM).status_code == 401
        assert client.post('/auth/login', data=FORM).status_code == 429
    clock[0] += 121
    login(client)
    assert client.post('/api/bootstrap', headers={'Origin': 'https://other.test'}).status_code == 403
    assert client.post('/api/bootstrap', headers={'Content-Length': str(review.MAX_REQUEST+1)}).status_code == 413


def test_credential_file_required(tmp_path):
    with pytest.raises(FileNotFoundError):
        review.load_account(tmp_path / 'none')
    bad = tmp_path / 'bad.json'
    bad.write_text('{"salt": "", "digest": "", "format": 1}', 'utf8')
    with pytest.raises(ValueError):
        review.load_account(bad)


def test_model_budget_counts_both_services_and_survives_restart(tmp_path, monkeypatch):
    store = tmp_path / 'budget.sqlite3'
    budget = review.ModelBudget(store, 2)
    monkeypatch.setattr(main.deepseek, 'request_guard', budget)
    for factory in (main.deepseek.client, main.web_search.client):
        with factory() as transport:
            hook, = transport.event_hooks['request']
            hook(None)
    with pytest.raises(HTTPException) as error:
        review.ModelBudget(store, 2)(None)
    assert error.value.status_code == 429


def test_webp_bundle_requires_session_no_second_compression(tmp_path, account, monkeypatch):
    monkeypatch.setattr(main, 'DB', tmp_path/'art.db')
    (tmp_path/'assets/scene').mkdir(parents=True)
    (tmp_path/'index.html').write_text('<html><head></head></html>', 'utf8')
    for path in ('assets/qiyu-logo.webp', 'assets/scene/archive-branch-warm.webp', 'assets/scene/tree.webp'):
        Image.new('RGBA', (8, 8), (120, 140, 80, 144)).save(tmp_path / path)
    raw = (tmp_path/'assets/scene/tree.webp').read_bytes()
    gate = review.ReviewGate(main.app, ORIGIN, account, tmp_path)
    with TestClient(gate, base_url=ORIGIN, headers={'Origin': ORIGIN}, follow_redirects=False) as client:
        assert client.get('/assets/scene/tree.webp').status_code == 401
        assert client.get('/auth/branch.webp').headers['content-type'] == 'image/webp'
        login(client)
        image = client.get('/assets/scene/tree.webp', headers={'Accept-Encoding': 'gzip'})
        assert image.headers['content-type'] == 'image/webp' and 'content-encoding' not in image.headers
        assert image.content == raw
