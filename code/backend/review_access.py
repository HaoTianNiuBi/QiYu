"""Single-account access for a separate review server. The local app stays private."""
import asyncio
import gzip
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from PIL import Image
from starlette.datastructures import MutableHeaders

COOKIE = '__Host-qiyu_review'
LIFETIME = 8 * 3600
ROOT = Path(__file__).resolve().parents[1]
CST = timezone(timedelta(hours=8))
MAX_REQUEST = 16 * 1024 * 1024


def verifier(username, password, salt):
    raw = (username + '\0' + password).encode('utf8')
    return hashlib.scrypt(raw, salt=salt, n=2 ** 17, r=8, p=1, dklen=32, maxmem=256 * 1024 ** 2)


def load_account(path):
    data = json.loads(path.read_text('utf8'))
    salt, digest = bytes.fromhex(data['salt']), bytes.fromhex(data['digest'])
    if data['format'] != 1 or len(salt) != 16 or len(digest) != 32:
        raise ValueError('登录配置不完整')
    return salt, digest


class ModelBudget:
    """Keep the request counter across restarts, without saving prompts or keys."""

    def __init__(self, path, limit=300):
        self.path, self.limit = path, limit
        self.lock = threading.Lock()
        self.recent = deque()

    def __call__(self, _request):
        with self.lock, sqlite3.connect(self.path) as db:
            stamp = time.monotonic()
            while self.recent and self.recent[0] < stamp - 60:
                self.recent.popleft()
            if len(self.recent) >= 30:
                raise HTTPException(429, '请求较多，请稍后再试。')
            day = datetime.now(CST).date().isoformat()
            db.execute('CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY, calls INTEGER)')
            updated = db.execute('''INSERT INTO usage VALUES (?,1)
                ON CONFLICT(day) DO UPDATE SET calls=calls+1 WHERE calls < ?''', (day, self.limit))
            if not updated.rowcount:
                raise HTTPException(429, '评审版今日模型额度已用完，明天再试。')
            self.recent.append(stamp)


def preview(path, size):
    """Deliver lightweight versions of the existing artwork on the login page."""
    with Image.open(path) as image, BytesIO() as out:
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
        image.save(out, 'WEBP', quality=83)
        return out.getvalue()


def _artwork(directory, name):
    path = directory / ('assets/' + name)
    return path.with_suffix('.webp') if path.with_suffix('.webp').is_file() else path.with_suffix('.png')


def site_assets(directory):
    # Pin one release in memory. Never serve paths from the working tree on request.
    files = {}
    types = {'.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml',
             '.ico': 'image/x-icon', '.png': 'image/png', '.webp': 'image/webp'}
    for path in (directory / 'assets').rglob('*'):
        if path.suffix not in types or not path.is_file() or not path.resolve().is_relative_to(directory.resolve()):
            continue
        if path.suffix == '.png' and path.with_suffix('.webp').is_file():
            continue  # current release references only the compact copy
        raw = path.read_bytes()
        kind = types[path.suffix]
        if kind == 'image/webp':
            content = None
        elif kind == 'image/png':
            content = preview(path, 256 if path.name == 'qiyu-logo.png' else 2400)
        else:
            content = gzip.compress(raw, compresslevel=6)
        files['/' + path.relative_to(directory).as_posix()] = (kind, raw, content)
    return files


class ReviewGate:
    def __init__(self, app, origin, account, static_dir, *, clock=time.monotonic):
        url = urlsplit(origin)
        if url.scheme != 'https' or not url.hostname or origin != 'https://' + url.hostname:
            raise ValueError('需要完整的 HTTPS 站点地址')
        self.app, self.host, self.origin, self.clock = app, url.hostname, origin, clock
        self.salt, self.digest = load_account(account)
        self.sessions = {}
        self.attempts = deque()
        self.checking = asyncio.Lock()
        self.login = (ROOT / 'review/login.html').read_text('utf8')
        self.index = (static_dir / 'index.html').read_text('utf8')
        self.assets = site_assets(static_dir)
        self.art = {
            '/auth/leaf.webp': preview(_artwork(static_dir, 'qiyu-logo'), 168),
            '/auth/branch.webp': preview(_artwork(static_dir, 'scene/archive-branch-warm'), 980),
        }

    def form(self, error='', status=200):
        # Only fixed, server-defined messages are inserted into this page.
        nonce = secrets.token_urlsafe(20)
        page = self.login.replace('LOGIN_ERROR', error).replace('SCRIPT_NONCE', nonce)
        return HTMLResponse(page, status, headers={'Content-Security-Policy':
            f"default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"})

    async def sign_in(self, request, previous):
        if request.headers.get('content-type', '').split(';')[0] != 'application/x-www-form-urlencoded':
            return self.form('请使用登录页重新登录。', 415)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 2048:
                return self.form('请检查账号和密码。', 413)
            data.extend(chunk)
        try:
            values = parse_qs(data.decode('utf8'), strict_parsing=True, max_num_fields=2, errors='strict')
            username, password = values['username'][0], values['password'][0]
            if not (1 <= len(username) <= 80 and 1 <= len(password) <= 160) or '\0' in username + password:
                raise ValueError()
        except (KeyError, ValueError):
            return self.form('请填写账号和密码。', 400)
        now = self.clock()
        # Only the dedicated loopback tunnel can reach this process. Also cap total
        # attempts, so masking the originating address never disables throttling.
        ip = request.headers.get('cf-connecting-ip', 'local')[:64]
        while self.attempts and self.attempts[0][0] < now - 120:
            self.attempts.popleft()
        if len(self.attempts) >= 30 or sum(addr == ip for _, addr in self.attempts) >= 6:
            return self.form('尝试次数过多，请两分钟后再试。', 429)
        if self.checking.locked():
            return self.form('正在处理登录，请稍后重试。', 429)
        async with self.checking:
            actual = await asyncio.to_thread(verifier, username, password, self.salt)
            if not hmac.compare_digest(self.digest, actual):
                self.attempts.append((now, ip))
                return self.form('账号或密码不正确。', 401)
        self.sessions.pop(previous, None)
        if len(self.sessions) >= 128:
            self.sessions.pop(next(iter(self.sessions)))
        token = secrets.token_urlsafe(32)
        self.sessions[token] = self.clock() + LIFETIME
        response = RedirectResponse('/', status_code=303)
        response.set_cookie(COOKIE, token, max_age=LIFETIME, path='/', httponly=True, secure=True, samesite='lax')
        return response

    async def route(self, request):
        path = request.scope['path']
        method = request.method
        if request.headers.get('host', '').lower() != self.host:
            return Response(status_code=421)
        if request.headers.get('x-forwarded-proto', request.scope['scheme']) != 'https':
            if method in ('GET', 'HEAD'):
                return RedirectResponse(self.origin + '/', status_code=308)
            return Response(status_code=403)
        if method not in ('GET', 'HEAD') and request.headers.get('origin') != self.origin:
            return Response(status_code=403)
        if method not in ('GET', 'HEAD', 'POST', 'PUT', 'DELETE', 'PATCH'):
            return Response(status_code=405)
        if path in self.art and method in ('GET', 'HEAD'):
            return Response(self.art[path], media_type='image/webp')
        now = self.clock()
        for key in [k for k, until in self.sessions.items() if until <= now]:
            del self.sessions[key]
        token = request.cookies.get(COOKIE, '')
        if path == '/auth/login' and method == 'POST':
            return await self.sign_in(request, token)
        if path == '/auth/logout' and method == 'POST':
            self.sessions.pop(token, None)
            response = Response(status_code=204)
            response.delete_cookie(COOKIE, path='/', secure=True, httponly=True, samesite='lax')
            return response
        if token not in self.sessions:
            if method in ('GET', 'HEAD') and path in ('/', '/index.html', '/auth/login'):
                return self.form()
            return JSONResponse({'detail': '请先登录。'}, status_code=401, headers={'X-Qiyu-Login': 'required'})
        if path == '/auth/session' and method == 'GET':
            return JSONResponse({'remaining': int(self.sessions[token] - now)})
        if path in ('/', '/index.html', '/auth/login') and method in ('GET', 'HEAD'):
            seconds = int(self.sessions[token] - now)
            meta = f'<meta name="qiyu-review" content="{seconds}">'
            return HTMLResponse(self.index.replace('</head>', meta + '</head>'))
        if path == '/api/model/key':
            return JSONResponse({'detail': '密钥由服务端管理。'}, status_code=403)
        if path in self.assets and method in ('GET', 'HEAD'):
            kind, raw, compressed = self.assets[path]
            if kind == 'image/png':
                if 'image/webp' in request.headers.get('accept', ''):
                    return Response(compressed, media_type='image/webp', headers={'Vary': 'Accept'})
            elif compressed is not None and 'gzip' in request.headers.get('accept-encoding', ''):
                return Response(compressed, media_type=kind,
                                headers={'Content-Encoding': 'gzip', 'Vary': 'Accept-Encoding'})
            return Response(raw, media_type=kind)
        if not path.startswith('/api/'):
            return Response(status_code=404)
        size = request.headers.get('content-length', '0')
        if not size.isascii() or not size.isdigit() or len(size) > 10 or int(size) > MAX_REQUEST:
            return JSONResponse({'detail': '请求过大，请分次提交。'}, status_code=413)
        return None

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'lifespan':
            return await self.app(scope, receive, send)
        if scope['type'] != 'http':
            return await send({'type': 'websocket.close', 'code': 1008})

        async def protected(message):
            if message['type'] == 'http.response.start':
                headers = MutableHeaders(scope=message)
                headers['Cache-Control'] = 'private, no-store'
                headers['Referrer-Policy'] = 'same-origin'
                headers['X-Content-Type-Options'] = 'nosniff'
                headers['X-Frame-Options'] = 'DENY'
                headers['X-Robots-Tag'] = 'noindex, nofollow, noarchive'
                headers['Strict-Transport-Security'] = 'max-age=86400'
                headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
                headers.setdefault('Content-Security-Policy',
                    "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                    "style-src 'self' 'unsafe-inline'; font-src 'self' data:; object-src 'none'; "
                    "frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
            await send(message)

        response = await self.route(Request(scope, receive))
        if response is not None:
            return await response(scope, receive, protected)
        # Count bytes even if the tunnel used chunked transfer.
        total = 0

        async def limited():
            nonlocal total
            event = await receive()
            total += len(event.get('body', b''))
            if total > MAX_REQUEST:
                raise HTTPException(413, '请求过大，请分次提交。')
            return event

        await self.app({**scope, 'scheme': 'https'}, limited, protected)
