"""Per-library public webpage tracking with explicit checks and a last-read baseline."""

import difflib
import ipaddress
import re
import socket
import threading
import time
import uuid
import zlib
from collections import Counter
from contextlib import contextmanager, ExitStack
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import urljoin

import anyio
import httpx
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

import agenda_dates
import knowledge_web
import web_search


SCHEMA = """
CREATE TABLE IF NOT EXISTS page_watches(
    owner TEXT NOT NULL, bid TEXT NOT NULL, id TEXT NOT NULL,
    title TEXT NOT NULL, url TEXT NOT NULL, interval_hours INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 1, checked_at INTEGER NOT NULL, changed_at INTEGER,
    error TEXT NOT NULL DEFAULT '', unread INTEGER NOT NULL DEFAULT 0,
    previous_text TEXT NOT NULL, current_text TEXT NOT NULL,
    PRIMARY KEY(owner,bid,id), UNIQUE(owner,bid,url)
);
"""

MAX_BYTES = 1024 * 1024
MAX_WATCHES = 12
_REDIRECTS = (301, 302, 303, 307, 308)
_NUMERIC_QUERY = re.compile(r'(?:id|aid|cid|nid|tid|pid|post|page|p|articleid|newsid|noticeid|categoryid|classid|'
                            r'channelid|sectionid|itemid|typeid|columnid|year|month)=[0-9]{1,10}', re.I)
_PRIVATE_PATH = re.compile(r'@|[\\?#;=\x00-\x1f]|\d{11,}|[a-z0-9_-]{40,}|'
                           r'password|token|api[-_]?key|session|signin|sign-in|login|oauth|authcode|'
                           r'身份证|学号|手机号|密码|密钥|验证码', re.I)
_PUBLIC_V6 = ipaddress.ip_network('2000::/3')
_busy = set()
_guard = threading.Lock()


class NewWatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(default='', max_length=100)
    url: str = Field(min_length=1, max_length=2048)
    intervalHours: Literal[0, 6, 24] = 0


class Check(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: int = Field(ge=1, strict=True)
    auto: StrictBool = False


class Edit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: int = Field(ge=1, strict=True)
    intervalHours: Literal[0, 6, 24] | None = None
    expectedIntervalHours: Literal[0, 6, 24] | None = None
    acknowledge: StrictBool = False


def _now():
    return int(time.time() * 1000)


def _url(value):
    """Check both the original address and every redirect before DNS or HTTP."""
    value = value.strip()
    if not web_search.is_web_url(value):
        raise HTTPException(422, '请填写完整的 http:// 或 https:// 公开网页地址，不要包含登录信息。')
    try:
        url = httpx.URL(value)
        if url.fragment.startswith(('/', '!')):
            raise HTTPException(422, '不支持通过脚本切换的页面，请改用可直接访问的详情页。')
        url = url.copy_with(fragment=None)
        host = knowledge_web._hostname(str(url))
    except (httpx.InvalidURL, ValueError, UnicodeError):
        host = None
    if not host or host.endswith(('.lan', '.localdomain', '.arpa', '.onion')):
        raise HTTPException(422, '仅支持公开域名及标准端口，不支持 IP 地址或内部网站。')
    if (_PRIVATE_PATH.search(url.path) or '%' in url.path or
            (url.query and not all(_NUMERIC_QUERY.fullmatch(part) for part in url.query.decode().split('&')))):
        raise HTTPException(422, '请移除登录、个人或跟踪参数，仅支持 id、page 等常用数字编号。')
    normalized = str(url.copy_with(host=host, raw_path=url.raw_path))
    if len(normalized) > 2048:
        raise HTTPException(422, '网页地址太长，请改用较短的原文链接。')
    return normalized


def _public(address):
    ip = ipaddress.ip_address(address)
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        return False
    if ip.version == 6:
        return ip in _PUBLIC_V6 and not ip.scope_id
    return address != '168.63.129.16'  # Platform endpoint on Azure hosts.


async def _resolve(host):
    records = await anyio.to_thread.run_sync(
        socket.getaddrinfo, host + '.', None, socket.AF_UNSPEC, socket.SOCK_STREAM, abandon_on_cancel=True)
    addresses = [entry[4][0] for entry in records]
    if not addresses or not all(_public(ip) for ip in addresses):
        raise HTTPException(422, '网页地址无法确认是公网地址，已停止访问。')
    return next((ip for ip in addresses if ':' not in ip), addresses[0])


async def _read(response):
    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
    if mime not in ('text/html', 'application/xhtml+xml', 'text/plain'):
        raise HTTPException(422, '仅支持网页和纯文本，请改用公告详情页或将附件上传到个人知识库。')
    encoding = response.headers.get('content-encoding', 'identity').lower()
    if encoding not in ('identity', 'gzip'):
        raise HTTPException(422, '暂不支持此网页使用的压缩格式。')
    too_large = '网页超过 1 MiB，请改用具体的通知详情页。'
    length = response.headers.get('content-length')
    if length and int(length) > MAX_BYTES:
        raise HTTPException(422, too_large)
    data = bytearray()
    async for chunk in response.aiter_raw():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(422, too_large)
        data.extend(chunk)
    if length and len(data) != int(length):
        raise HTTPException(502, '网页未完整加载，请稍后重试。')
    # A few sites gzip even when sent Accept-Encoding: identity. Limit both
    # transfer and expanded bytes, and never accept a partial snapshot.
    if encoding == 'gzip':
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            data = decoder.decompress(data, MAX_BYTES + 1)
        except zlib.error:
            raise HTTPException(502, '网页压缩内容损坏，请稍后重试。') from None
        if len(data) > MAX_BYTES:
            raise HTTPException(422, too_large)
        if not decoder.eof or decoder.unused_data:
            raise HTTPException(502, '网页压缩内容不完整或格式不受支持。')
    return bytes(data), mime, response.charset_encoding


async def _download(address):
    with anyio.fail_after(12):
        for _ in range(4):
            url = httpx.URL(address)
            host = url.raw_host.decode()
            ip = await _resolve(host)
            # Connect only to the validated IP. The original hostname is still used
            # for virtual hosting and certificate verification. No cookies cross hops.
            async with httpx.AsyncClient(trust_env=False, timeout=6, follow_redirects=False) as client:
                async with client.stream('GET', url.copy_with(host=ip),
                                         headers={'Host': host, 'Accept-Encoding': 'identity'},
                                         extensions={'sni_hostname': host}) as response:
                    if response.status_code in _REDIRECTS and 'location' in response.headers:
                        address = _url(urljoin(address, response.headers['location']))
                        target = httpx.URL(address)
                        if (target.raw_host.removeprefix(b'www.') != url.raw_host.removeprefix(b'www.')
                                or (url.scheme == 'https' and target.scheme != 'https')):
                            raise HTTPException(422, '网页跳转到了其他站点或非加密地址，请直接填写最终公开网页地址。')
                        continue
                    if response.status_code != 200:
                        raise HTTPException(502, f'网站返回 {response.status_code}，请确认网页可公开访问。')
                    return await _read(response)
    raise HTTPException(422, '网页跳转次数过多，请填写最终公开网页地址。')


class _Page(HTMLParser):
    blocks = set('address article aside blockquote br div dl dt dd h1 h2 h3 h4 h5 h6 hr li main ol p pre section tr ul'.split())
    hidden = {'script', 'style', 'noscript', 'svg', 'template', 'nav', 'footer'}

    def __init__(self):
        super().__init__()
        self.title = []
        self.parts = []
        self.in_title = False
        self.skip = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.skip.append(tag)
        elif not self.skip:
            if tag == 'title':
                self.in_title = True
            elif tag in self.blocks:
                self.parts.append('\n')
            elif tag in ('td', 'th'):
                self.parts.append(' ')
            elif tag == 'input' and (dict(attrs).get('type') or '').lower() == 'password':
                raise HTTPException(422, '检测到登录表单，请改用无需登录的公开详情页。')

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip[-1] == tag:
                self.skip.pop()
        elif tag == 'title':
            self.in_title = False
        elif tag in self.blocks:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.skip:
            (self.title if self.in_title else self.parts).append(re.sub(r'\s+', ' ', data))


def _extract(data, mime, charset):
    charset = (charset or '').lower()
    encodings = ['utf-8-sig', 'gb18030']
    if charset in {'gbk', 'gb2312', 'gb18030'}:
        encodings.reverse()
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise HTTPException(422, '网页文字编码暂不支持，请改用 UTF-8 或 GBK 网页。')
    title = ''
    if mime != 'text/plain':
        page = _Page()
        page.feed(text)
        page.close()
        title = ' '.join(''.join(page.title).split())[:100]
        text = ''.join(page.parts)
    lines = [' '.join(line.split()) for line in text.splitlines() if line.strip()]
    body = '\n'.join(lines)
    if not body or '\x00' in body:
        raise HTTPException(422, '没有读到可用正文，请改用无需登录或运行脚本的公开网页。')
    if len(body) > 60_000 or len(lines) > 2500:
        raise HTTPException(422, '网页正文过长，请改用不超过 6 万字和 2500 行的详情页。')
    return title, body


def fetch_page(url):
    try:
        return _extract(*anyio.run(_download, _url(url)))
    except (httpx.TimeoutException, TimeoutError):
        raise HTTPException(504, '读取网页超时，请稍后重试。') from None
    except socket.gaierror:
        raise HTTPException(502, '无法解析网站域名，请检查网址或网络。') from None
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        raise HTTPException(502, '暂时无法连接网站，请检查网络或网站证书。') from None
    except (ValueError, AssertionError):
        raise HTTPException(422, '网页格式无法解析，请换用其他公开详情页。') from None


def _numbered(lines):
    counts = Counter()
    result = []
    for line in lines:
        counts[line] += 1
        result.append((line, counts[line]))
    return result


def _changed_blocks(old, new):
    matcher = difflib.SequenceMatcher(None, old, new)
    for tag, a, b, x, y in matcher.get_opcodes():
        if tag == 'equal':
            continue
        removed, added = old[a:b], new[x:y]
        # On long pages difflib ignores frequent lines as anchors. Match their
        # occurrences locally so repeated links don't fill the preview. Unique
        # keys avoid comparing every copy of a link with every other copy.
        if tag == 'replace' and matcher.bpopular.intersection(removed, added):
            local = difflib.SequenceMatcher(None, _numbered(removed), _numbered(added))
            for op, i, j, k, m in local.get_opcodes():
                if op != 'equal':
                    yield removed[i:j], added[k:m]
        else:
            yield removed, added


def _difference(previous, current):
    """Return only changed lines, in source order, with bounded display excerpts."""
    before, after, truncated = [], [], False
    if not previous or previous == current:
        return before, after, truncated
    for removed, added in _changed_blocks(previous.splitlines(), current.splitlines()):
        for target, lines, opposite in ((before, removed, added), (after, added, removed)):
            for index, line in enumerate(lines):
                if len(target) >= 12:
                    truncated = True
                    break
                if len(line) > 280:
                    truncated = True
                    # A deadline often changes near the end of a long paragraph.
                    # Show that part rather than two identical prefixes.
                    other = opposite[index] if index < len(opposite) else ''
                    prefix = next((i for i, (u, v) in enumerate(zip(line, other)) if u != v),
                                  min(len(line), len(other)))
                    start = min(len(line) - 280, max(0, prefix - 100))
                    line = ('…' if start else '') + line[start:start+280] + ('…' if start+280 < len(line) else '')
                target.append(line)
    return before, after, truncated


def _summary(row):
    return {'id': row['id'], 'title': row['title'], 'intervalHours': row['interval_hours'],
            'checkedAt': row['checked_at'], 'version': row['version'], 'unread': bool(row['unread']),
            'error': row['error']}


def _watch(row):
    before, after, truncated = _difference(row['previous_text'], row['current_text'])
    available = not row['error'] and agenda_dates.can_schedule(agenda_dates.changed_lines(after, row['current_text']))
    return _summary(row) | {'url': row['url'], 'changedAt': row['changed_at'],
                            'canSchedule': available,
                            'before': before, 'after': after, 'truncated': truncated}


def _rows(c, who, bid, columns='*'):
    return c.execute(f'''SELECT {columns} FROM page_watches WHERE owner=? AND bid=?
                         ORDER BY unread DESC, changed_at DESC, rowid DESC''', (who, bid))


def summary(c, who, bid):
    return [_summary(r) for r in _rows(c, who, bid, 'id,title,interval_hours,checked_at,version,unread,error')]


def list_watches(c, who, bid):
    return [_watch(r) for r in _rows(c, who, bid)]


def export_watches(c, who, bid):
    return [_watch(r) | {'previousText': r['previous_text'], 'currentText': r['current_text']}
            for r in _rows(c, who, bid)]


def _get(c, who, bid, identifier, version=None, *, expected_interval=None):
    row = c.execute('SELECT * FROM page_watches WHERE owner=? AND bid=? AND id=?',
                    (who, bid, identifier)).fetchone()
    if not row:
        raise HTTPException(404, '此网页关注已不存在，请刷新。')
    # A poll can advance the version while the frequency dialog is open.
    # Only a frequency-only edit may compare the old setting instead.
    if expected_interval is not None and row['interval_hours'] != expected_interval:
        raise HTTPException(409, '检查频率已在其他窗口更改，请关闭后重新设置。')
    if version is not None and (version > row['version'] or
                                (version < row['version'] and expected_interval is None)):
        raise HTTPException(409, '网页关注已更新，请刷新后再操作。')
    return row


def _check_new(c, who, bid, url):
    urls = {row[0] for row in _rows(c, who, bid, 'url')}
    if url in urls:
        raise HTTPException(409, '当前记忆库已关注这个网页。')
    if len(urls) >= MAX_WATCHES:
        raise HTTPException(422, f'每个记忆库最多关注 {MAX_WATCHES} 个网页。')


@contextmanager
def _claim(who, bid, url):
    # Avoid duplicate network requests if two tabs see the same due check.
    key = (who, bid, url)
    with _guard:
        if key in _busy:
            raise HTTPException(409, '正在检查这个网页，请稍后刷新。')
        _busy.add(key)
    try:
        yield
    finally:
        with _guard:
            _busy.discard(key)


def register(app, planning_scope, data_control):
    path = '/api/planning/{bid}/watches'

    @contextmanager
    def writing(request, bid, expected=None):
        with planning_scope(request, bid) as (c, who):
            if expected is not None and who != expected:
                raise HTTPException(409, '空间已变更，请刷新后重试。')
            data_control.require_workspace(c, who)
            yield c, who
            data_control.advance(c, who)

    @app.get(path)
    def watches(bid: str, request: Request, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        with planning_scope(request, bid) as (c, who):
            return list_watches(c, who, bid)

    @app.post(path)
    def create(bid: str, request: Request, body: NewWatch):
        url = _url(body.url)
        with ExitStack() as stack:
            with planning_scope(request, bid) as (c, who):
                _check_new(c, who, bid, url)
                stack.enter_context(_claim(who, bid, url))
            page_title, text = fetch_page(url)
            title = body.title.strip() or page_title or httpx.URL(url).raw_host.decode()[:100]
            with writing(request, bid, who) as (c, owner):
                _check_new(c, owner, bid, url)
                identifier = uuid.uuid4().hex
                c.execute('''INSERT INTO page_watches(owner,bid,id,title,url,interval_hours,checked_at,
                             previous_text,current_text) VALUES (?,?,?,?,?,?,?,'',?)''',
                          (owner, bid, identifier, title, url, body.intervalHours, _now(), text))
                return _watch(_get(c, owner, bid, identifier))

    @app.post(path + '/{identifier}/check')
    def check(bid: str, identifier: str, request: Request, body: Check):
        with ExitStack() as stack:
            with planning_scope(request, bid) as (c, who):
                row = _get(c, who, bid, identifier, body.version)
                if body.auto:
                    if not row['interval_hours']:
                        raise HTTPException(403, '此网页仅允许手动检查。')
                    if _now() < row['checked_at'] + row['interval_hours'] * 3_600_000:
                        return _watch(row)
                stack.enter_context(_claim(who, bid, row['url']))
            # No transaction during network I/O. A failed poll must not replace
            # the last working copy, or hide a change the user hasn't read.
            error = ''
            try:
                _, text = fetch_page(row['url'])
            except HTTPException as exc:
                error, text = exc.detail, row['current_text']
            with writing(request, bid, who) as (c, owner):
                row = _get(c, owner, bid, identifier, body.version)
                stamp = _now()
                previous, changed, unread = row['previous_text'], row['changed_at'], row['unread']
                if text != row['current_text']:
                    if not unread:
                        previous = row['current_text']
                    unread = text != previous
                    changed = stamp if unread else None
                c.execute('''UPDATE page_watches SET checked_at=?, changed_at=?, previous_text=?, current_text=?,
                             unread=?, error=?, version=version+1 WHERE owner=? AND bid=? AND id=?''',
                          (stamp, changed, previous, text, unread, error, owner, bid, identifier))
                return _watch(_get(c, owner, bid, identifier))

    @app.patch(path + '/{identifier}')
    def edit(bid: str, identifier: str, request: Request, body: Edit):
        if body.intervalHours is None and not body.acknowledge:
            raise HTTPException(422, '请选择检查频率或确认已读。')
        with writing(request, bid) as (c, who):
            _get(c, who, bid, identifier, body.version,
                 expected_interval=None if body.acknowledge else body.expectedIntervalHours)
            c.execute('''UPDATE page_watches SET interval_hours=coalesce(?, interval_hours),
                         unread=CASE WHEN ? THEN 0 ELSE unread END, version=version+1
                         WHERE owner=? AND bid=? AND id=?''',
                      (body.intervalHours, body.acknowledge, who, bid, identifier))
            return _watch(_get(c, who, bid, identifier))

    @app.delete(path + '/{identifier}')
    def remove(bid: str, identifier: str, request: Request, version: int):
        with writing(request, bid) as (c, who):
            _get(c, who, bid, identifier, version)
            c.execute('DELETE FROM page_watches WHERE owner=? AND bid=? AND id=?', (who, bid, identifier))
            return {'ok': True}
