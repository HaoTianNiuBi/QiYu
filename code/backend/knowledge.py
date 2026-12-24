"""Personal source files for one workspace and memory library."""

import base64
import logging
import os
import re
import shutil
import subprocess
import threading
import unicodedata
from datetime import date
from functools import lru_cache
from io import BytesIO
from pathlib import Path, PurePath
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from attachment_images import normalize_ocr, validate_image
from pdf_extract import read_pdf

import knowledge_web
import attachment_layout


MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TEXT_CHARS = 60_000
KINDS = {'notice', 'award', 'other'}
MIME_TYPES = {
    '.txt': 'text/plain', '.md': 'text/markdown', '.pdf': 'application/pdf',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp',
}
QUOTABLE_FIELDS = 'id,title,filename,kind,mime,size,status,created,updated,version'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS knowledge_school(
    owner TEXT NOT NULL, bid TEXT NOT NULL, name TEXT NOT NULL, url TEXT NOT NULL,
    PRIMARY KEY(owner,bid)
);
CREATE TABLE IF NOT EXISTS knowledge_files(
    owner TEXT NOT NULL, bid TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL,
    filename TEXT NOT NULL, kind TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL,
    status TEXT NOT NULL, text TEXT NOT NULL, content BLOB NOT NULL,
    created INTEGER NOT NULL, updated INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(owner,bid,id)
);
CREATE TABLE IF NOT EXISTS knowledge_warnings(
    owner TEXT NOT NULL, bid TEXT NOT NULL, id TEXT NOT NULL, warning TEXT NOT NULL,
    PRIMARY KEY(owner,bid,id),
    FOREIGN KEY(owner,bid,id) REFERENCES knowledge_files(owner,bid,id) ON DELETE CASCADE
);
'''


def _summary(row):
    result = {field: row[field] for field in QUOTABLE_FIELDS.split(',')}
    if row['warning']:
        result['warning'] = row['warning']
    return result


def list_files(c, who, bid):
    return [_summary(row) for row in c.execute(f'''SELECT {QUOTABLE_FIELDS},warning FROM knowledge_files LEFT JOIN knowledge_warnings USING(owner,bid,id)
        WHERE owner=? AND bid=? ORDER BY updated DESC,id''', (who, bid))]


def get_file(c, who, bid, identifier):
    row = c.execute('SELECT * FROM knowledge_files LEFT JOIN knowledge_warnings USING(owner,bid,id) WHERE owner=? AND bid=? AND id=?', (who, bid, identifier)).fetchone()
    if row is None:
        raise HTTPException(404, '资料不存在或不在当前记忆库')
    return {**_summary(row), 'text': row['text'], 'content': row['content']}


def school(c, who, bid):
    row = c.execute('SELECT name,url FROM knowledge_school WHERE owner=? AND bid=?', (who, bid)).fetchone()
    return dict(row) if row else {'name': '', 'url': ''}


def save_school(c, who, bid, name, url):
    name = name.strip()
    try:
        url = knowledge_web.school_url(url)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if len(name) > 100:
        raise HTTPException(422, '学校名称最多 100 字')
    if name or url:
        c.execute('''INSERT INTO knowledge_school(owner,bid,name,url) VALUES(?,?,?,?)
            ON CONFLICT(owner,bid) DO UPDATE SET name=excluded.name,url=excluded.url''', (who, bid, name, url))
    else:
        c.execute('DELETE FROM knowledge_school WHERE owner=? AND bid=?', (who, bid))
    return {'name': name, 'url': url}


def safe_filename(filename):
    name = filename.replace('\\', '/').rsplit('/', 1)[-1].strip()
    if not name or len(name) > 180 or re.search(r'[\x00-\x1f\x7f]', name):
        raise HTTPException(422, '文件名无效或超过 180 字')
    return name


def _file_title(title, filename):
    title = (title or '').strip() or PurePath(filename).stem
    if not title or len(title) > 180:
        raise HTTPException(422, '资料名称需为 1 到 180 字')
    return title


def _file_kind(kind):
    if kind not in KINDS:
        raise HTTPException(422, '资料类型无效')
    return kind


def _text(content):
    encodings = ('utf-16',) if content.startswith((b'\xff\xfe', b'\xfe\xff')) else ('utf-8-sig', 'gb18030')
    for encoding in encodings:
        try:
            result = content.decode(encoding)
        except UnicodeError:
            continue
        if '\x00' not in result:
            return result
    raise HTTPException(422, '无法读取文本文档，请另存为 UTF-8 后上传')


def _docx(content):
    namespace = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    with ZipFile(BytesIO(content)) as archive:
        document = archive.getinfo('word/document.xml')
        if document.file_size > MAX_FILE_BYTES:
            raise HTTPException(422, 'Word 文档正文过大')
        xml = archive.read(document)
    if re.search(rb'<!\s*(?:DOCTYPE|ENTITY)', xml.replace(b'\0', b''), re.IGNORECASE):
        raise HTTPException(422, 'Word 文档格式不受支持')
    root = ElementTree.fromstring(xml)
    return attachment_layout.word_document(root, namespace)


WINDOWS_OCR = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] > $null
[Windows.Storage.FileAccessMode, Windows.Storage, ContentType=WindowsRuntime] > $null
[Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime] > $null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] > $null
[Windows.Graphics.Imaging.BitmapTransform, Windows.Graphics.Imaging, ContentType=WindowsRuntime] > $null
[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime] > $null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] > $null
[Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime] > $null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] > $null
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Length -eq 1 -and
    $_.GetParameters().Length -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Get-Result($operation, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.GetAwaiter().GetResult()
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('zh-Hans-CN'))
if (!$engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if (!$engine) { exit 0 }
$file = Get-Result ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:QIYU_OCR_IMAGE)) ([Windows.Storage.StorageFile])
$stream = Get-Result ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Get-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$maxDimension = [Math]::Max($decoder.PixelWidth, $decoder.PixelHeight)
if ($maxDimension -gt 15000 -or [long]$decoder.PixelWidth * $decoder.PixelHeight -gt 32000000) { exit 0 }
$transform = [Windows.Graphics.Imaging.BitmapTransform]::new()
$scale = [Math]::Min(1, [Windows.Media.Ocr.OcrEngine]::MaxImageDimension / $maxDimension)
$transform.ScaledWidth = [uint32][Math]::Max(1, [Math]::Floor($decoder.PixelWidth * $scale))
$transform.ScaledHeight = [uint32][Math]::Max(1, [Math]::Floor($decoder.PixelHeight * $scale))
$bitmap = Get-Result ($decoder.GetSoftwareBitmapAsync(
    [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore,
    $transform, [Windows.Graphics.Imaging.ExifOrientationMode]::RespectExifOrientation,
    [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result = Get-Result ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$rows = [System.Text.StringBuilder]::new()
[void]$rows.AppendLine('QY1')
$lineIndex = 0
foreach ($line in $result.Lines) {
    foreach ($word in $line.Words) {
        $rect = $word.BoundingRect
        $values = @($lineIndex, [int]$rect.X, [int]$rect.Y, [int]$rect.Width, [int]$rect.Height, $word.Text)
        [void]$rows.AppendLine(($values -join "`t"))
    }
    $lineIndex++
}
if ($lineIndex -gt 0) { [Console]::Write($rows.ToString()) }
'''


@lru_cache(maxsize=1)
def _tesseract_command():
    executable = shutil.which('tesseract')
    if not executable:
        return None
    try:
        result = subprocess.run([executable, '--list-langs'], check=True, capture_output=True, timeout=5,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return None
    installed = set(result.stdout.decode('utf-8', errors='replace').split())
    languages = '+'.join(language for language in ('chi_sim', 'eng') if language in installed)
    return (executable, languages) if languages else None


def _run_ocr(command, environment):
    return subprocess.run(command, check=True, capture_output=True, timeout=15, env=environment,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout.decode('utf-8').strip()


_ocr_lock = threading.Lock()


@lru_cache(maxsize=1)
def _rapid_engine():
    # The optional Linux wheel includes the models. No network OCR service.
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def _image(content, extension):
    if os.getenv('QIYU_OCR_ENGINE', 'auto').lower() == 'rapidocr':
        try:
            with _ocr_lock:
                lines, _ = _rapid_engine()(content)
            result = attachment_layout.polygons(lines or [])
            if result.strip():
                return normalize_ocr(result.strip())
        except Exception as error:
            # A broken optional runtime must not lose the original upload.
            logging.getLogger(__name__).warning('RapidOCR unavailable (%s)', type(error).__name__)
    with TemporaryDirectory(prefix='qiyu-ocr-') as directory:
        path = Path(directory, f'image{extension}').resolve()
        path.write_bytes(content)
        if os.name == 'nt':
            executable = Path(os.environ.get('SystemRoot', 'C:/Windows'), 'System32/WindowsPowerShell/v1.0/powershell.exe')
            encoded = base64.b64encode(WINDOWS_OCR.encode('utf-16-le')).decode('ascii')
            arguments = [str(executable), '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded]
            try:
                text = _run_ocr(arguments, {**os.environ, 'QIYU_OCR_IMAGE': str(path)})
            except (OSError, UnicodeError, subprocess.SubprocessError):
                text = ''
            if text:
                return attachment_layout.tsv(text.replace('\r\n', '\n'), windows=True)
        if command := _tesseract_command():
            executable, languages = command
            try:
                return attachment_layout.tsv(
                    _run_ocr([executable, str(path), 'stdout', '-l', languages, '--psm', '6', 'tsv'], None))
            except (OSError, UnicodeError, subprocess.SubprocessError):
                pass
    return ''


def parse_file(filename, content):
    filename = safe_filename(filename)
    extension = PurePath(filename).suffix.lower()
    mime = MIME_TYPES.get(extension)
    if mime is None:
        raise HTTPException(415, '支持 TXT、Markdown、PDF、DOCX、PNG、JPG 和 WebP')
    if not content or len(content) > MAX_FILE_BYTES:
        raise HTTPException(413, '文件需大于 0 且不超过 8 MB')
    warning = ''
    try:
        if extension in ('.txt', '.md'):
            result = _text(content)
        elif extension == '.docx':
            result = _docx(content)
        elif extension == '.pdf':
            if b'%PDF-' not in content[:1024]:
                raise HTTPException(422, '文件不是有效的 PDF')
            result, warning = read_pdf(content, _image, MAX_TEXT_CHARS)
        else:
            validate_image(content, extension)
            result = _image(content, extension)
    except (BadZipFile, KeyError, ElementTree.ParseError, RecursionError, ValueError) as error:
        raise HTTPException(422, '无法读取该文件，请检查文件格式或重新导出') from error
    result = result.replace('\x00', '').strip()
    if len(result) > MAX_TEXT_CHARS:
        warning += '正文超过 60,000 字，只保留了前 60,000 字，请拆分后上传。'
        result = result[:MAX_TEXT_CHARS]
    status = ('partial' if warning else 'ready') if result else 'needs_text'
    return {'mime': mime, 'text': result, 'status': status, **({'warning': warning} if warning else {})}


def save_file(c, who, bid, identifier, filename, title, kind, content, parsed, stamp):
    name = safe_filename(filename)
    c.execute('''INSERT INTO knowledge_files(owner,bid,id,title,filename,kind,mime,size,status,text,content,created,updated)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        (who, bid, identifier, _file_title(title, name), name, _file_kind(kind), parsed['mime'],
         len(content), parsed['status'], parsed['text'], content, stamp, stamp))
    if parsed.get('warning'):
        c.execute('INSERT INTO knowledge_warnings(owner,bid,id,warning) VALUES(?,?,?,?)',
                  (who, bid, identifier, parsed['warning']))
    return _metadata(c, who, bid, identifier)


def _metadata(c, who, bid, identifier):
    row = c.execute(f'SELECT {QUOTABLE_FIELDS},warning FROM knowledge_files LEFT JOIN knowledge_warnings USING(owner,bid,id) WHERE owner=? AND bid=? AND id=?',
                    (who, bid, identifier)).fetchone()
    if row is None:
        raise HTTPException(404, '资料不存在或不在当前记忆库')
    return _summary(row)


def edit_file(c, who, bid, identifier, title, kind, text, stamp, version=None, *, confirmed=False):
    current = _metadata(c, who, bid, identifier)
    if version is not None and version != current['version']:
        raise HTTPException(409, '资料已更新，请重新打开后再修改')
    text = text.strip()
    if current['status'] == 'partial' and (not confirmed or not text):
        raise HTTPException(422, '请对照原件核对并补全可读内容后确认')
    if len(text) > MAX_TEXT_CHARS or '\x00' in text:
        raise HTTPException(422, '资料正文最多 60,000 字')
    c.execute('''UPDATE knowledge_files SET title=?,kind=?,text=?,status=?,updated=?,version=version+1
        WHERE owner=? AND bid=? AND id=?''',
        (_file_title(title, current['filename']), _file_kind(kind), text, 'ready' if text else 'needs_text',
         stamp, who, bid, identifier))
    c.execute('DELETE FROM knowledge_warnings WHERE owner=? AND bid=? AND id=?', (who, bid, identifier))
    return _metadata(c, who, bid, identifier)


def delete_file(c, who, bid, identifier):
    return bool(c.execute('DELETE FROM knowledge_files WHERE owner=? AND bid=? AND id=?',
                          (who, bid, identifier)).rowcount)


def export_library(c, who, bid):
    rows = c.execute('SELECT * FROM knowledge_files LEFT JOIN knowledge_warnings USING(owner,bid,id) WHERE owner=? AND bid=? ORDER BY created,id', (who, bid))
    return {'school': school(c, who, bid), 'files': [
        {**_summary(row), 'text': row['text'], 'base64': base64.b64encode(row['content']).decode('ascii')}
        for row in rows
    ]}


DEADLINE_QUERY = re.compile(r'截止|截至|还(?:有|剩)(?:几|多少)天|什么时候(?:结束|报名|提交|交)|'
                            r'(?:竞赛|比赛|赛事|项目).{0,8}结束|(?:最晚|哪天|何时|几号).{0,6}(?:交(?:作品|件|稿)|提交|报名)|'
                            r'(?:交件|交稿|提交|报名|交作品).{0,8}(?:哪天|哪一天|几号|何时|最晚)')
RESUME_QUERY = re.compile(r'简历|履历|自我介绍|个人陈述|求职|面试介绍')
RECOMMEND_QUERY = re.compile(r'(?:推荐|适合|机会|能(?:参加|报名)).{0,20}(?:比赛|竞赛|项目)|(?:比赛|竞赛|项目).{0,20}(?:推荐|适合|机会|能参加)')
SCHOOL_QUESTION = re.compile(
    r'(?:(?:你(?:还)?(?:记得|知道))?我(?:现在|目前|转学后)?(?:是(?:哪(?:所|个)?|什么)(?:学校|大学|学院)(?:的)?|'
    r'(?:在|就读于|来自)(?:哪(?:所|个)?|什么)(?:学校|大学|学院)(?:(?:读书|上学|就读|读(?:大[一二三四五])?))?|'
    r'(?:在)?(?:哪儿|哪里|哪)(?:读书|上学|上大学|读大[一二三四五]))|我(?:的)?学校(?:是(?:哪(?:所|个)?|什么)(?:学校|大学|学院)?|叫什么))'
    r'(?:的?吗|呢|呀|啊)?[。？?！!]*'
)
SCHOOL_AFFILIATION = re.compile(
    r'(?:我(?:现在|目前)?(?:就读于|毕业于|读的是)|我的学校是|本人就读于).{1,45}(?:大学|学院|学校|中学|职校|高专)|'
    r'我(?:现在|目前)?(?:是.{1,45}(?:大学|学院|学校|中学|职校|高专)(?:的(?:学生)?|学生)|'
    r'在.{1,45}(?:大学|学院|学校|中学|职校|高专)(?:读书|上学|就读|(?:上|读)(?:大|研)[一二三四五]))'
)
PERSONAL_REFERENCE = re.compile(
    r'(?:我(?:(?:的|有哪些|有什么).{0,4}(?:学校|资料|证书|奖项|经历|偏好|条件|情况|目标)|'
    r'上传|保存过|传过|说过|填过|拿过|得过|获过|刚(?:获得|获奖|拿到))|'
    r'(?:适合|结合|根据|参考)我|个人(?:资料|情况|经历)|参赛偏好|记忆库)'
)
PERSONAL_OPPORTUNITY = re.compile(
    r'我(?:能|可以|符合|适合)|适合我|我.{0,6}(?:条件|资格|证书|经历|偏好)|'
    r'(?:资格|条件).{0,8}我|(?:结合|根据|参考)(?:我的|我上传|个人)'
)
QUERY_FILLER = re.compile(r'我想知道|能不能|帮我|请问|告诉我|看一下|查一下|什么时候|还有(?:几|多少)天|还剩(?:几|多少)天|多少天|什么时间|'
                          r'比赛|竞赛|竞赛通知|通知|有多久|到期|报名|截止|结束|提交|提醒|多久|这个|那个|这次|该项|是哪天|几号|'
                          r'我上传的|知识库|资料库|找一下|我要知道|时间|现在|现在是|哪天|什么时候|最新|官网|文件|资料|呢|吗')
WORD_RE = re.compile(r'[a-z0-9]+|[\u3400-\u9fff]+')
PRIVATE_FILE_TEXT = re.compile(r'学生证号|学号|证书编号|证件编号|证件号码?|电子邮箱|电子邮件|联系电话|身份证|手机号|'
                               r'(?<=[\w.+-])@[\w.-]+\.[a-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)|'
                               r'(?:API密钥|api[-_]?key|密码|登录令牌)[:=]|sk-[a-z\d_-]{18,}', re.IGNORECASE)


def file_line_allowed(text, permitted):
    """Apply identical checks to plain text and text with OCR spacing."""
    compact = ''.join(unicodedata.normalize('NFKC', text).split())
    return (not PRIVATE_FILE_TEXT.search(compact) and permitted(text)
            and (compact == text or permitted(compact)))


def _words(text):
    words = set()
    for group in WORD_RE.findall(unicodedata.normalize('NFKC', text).lower()):
        if group.isascii():
            if len(group) > 1:
                words.add(group)
        else:
            words.update(group[index:index + width] for width in (2, 3) for index in range(len(group) - width + 1))
    return words


def _kind_for(query):
    if DEADLINE_QUERY.search(query) or RECOMMEND_QUERY.search(query):
        return 'notice'
    if RESUME_QUERY.search(query):
        return 'award'
    return None


def asks_own_school(text):
    direct = re.sub(r'[？?。，,！!\s]+(?:请)?(?:只)?(?:用|说|回答)?一句话(?:回答)?[。！!]*$', '', text.strip())
    return bool(SCHOOL_QUESTION.fullmatch(direct))


def personal_opportunity(text):
    return bool(re.search(r'比赛|竞赛|赛事|项目|参赛|报名|赛项', text)
                and (PERSONAL_OPPORTUNITY.search(text) or PERSONAL_REFERENCE.search(text)))


def personal_question(text):
    return bool(asks_own_school(text) or personal_opportunity(text) or RESUME_QUERY.search(text)
                or PERSONAL_REFERENCE.search(text))


def uses_school_context(text):
    return bool(asks_own_school(text) or personal_opportunity(text) or RESUME_QUERY.search(text)
                or re.search(r'学校|院校|就读|教育背景', text))


def evidence(c, who, bid, query, permitted, *, include_awards=False):
    if bid is None:
        return []
    target = _kind_for(query)
    terms = _words(QUERY_FILLER.sub(' ', query))
    title_terms = terms - {'材料', '资料', '文件', '附件'} if len(terms) > 1 else terms
    rows = c.execute('''SELECT id,title,filename,kind,text,version FROM knowledge_files
        WHERE owner=? AND bid=? AND status='ready' ORDER BY updated DESC,id''', (who, bid)).fetchall()
    deadline = bool(DEADLINE_QUERY.search(query))
    sole_notice = not terms and deadline and sum(row['kind'] == 'notice' for row in rows) == 1
    import semantic_retrieval as semantic
    import semantic_rerank as rerank
    # The two rankers share the very same access-controlled view of each file.
    eligible = []
    wanted = semantic.lost_items(query)
    for row in rows:
        personal_award = include_awards and row['kind'] == 'award'
        if target is not None and row['kind'] not in (target, 'other') and not personal_award:
            continue
        identity = (row['title'], row['filename'])
        if any(not file_line_allowed(item, permitted) for item in identity):
            continue
        title_score = len(title_terms & _words(' '.join(identity))) * 4
        lines = []
        for line in (value.strip() for value in row['text'].splitlines() if value.strip()):
            # Preserve grouping while omitting private details on adjacent source lines.
            lines.append(line if file_line_allowed(line, permitted) else '…')
        if wanted and semantic.mismatched_items(wanted, '\n'.join([*identity, *lines])):
            continue
        eligible.append((row, lines, personal_award, title_score))

    expand = (not deadline and not RESUME_QUERY.search(query) and
              not RECOMMEND_QUERY.search(query) and semantic.should_expand(query))
    nearby = semantic.best_matches(query, [(row['id'], enumerate(lines)) for row, lines, _, _ in eligible]) if expand else {}
    matches = []
    located = set()
    for row, lines, personal_award, title_score in eligible:
        related = nearby.get(row['id'])
        passages = []
        for start in range(len(lines)):
            passage = '\n'.join(lines[start:start + 3])[:620]
            if not passage.replace('…', '').strip() or not permitted(passage):
                continue
            lexical = len(terms & _words(passage))
            boost = 3 * bool(DEADLINE_QUERY.search(passage)) if target == 'notice' else 0
            if (target == 'award' or row['kind'] == 'award') and re.search(r'获奖|一等奖|二等奖|三等奖|优秀奖', passage):
                boost += 3
            if related and start == related[1]:
                boost += related[0]
                if related[2] >= 420:
                    # A hit near the end of a very long line must survive clipping.
                    passage = lines[start][max(0, related[2] - 180):related[2] + 260]
                    if not permitted(passage):
                        continue
            passages.append((lexical * 2 + boost, lexical, start, passage))
        if not passages:
            continue
        best = max(item[1] for item in passages)
        broad = target == 'award' or sole_notice or bool(RECOMMEND_QUERY.search(query) and not deadline)
        # A short certificate is one unit. A stride of two with three-line
        # windows previously dropped the award between event and date.
        short = '\n'.join(lines)
        focused = attachment_layout.focus(query, short)
        if not (focused or title_score or best or related or (broad and row['kind'] == target) or personal_award):
            continue
        certificates = (list(attachment_layout.certificates(short)) if
                        row['kind'] == 'award' and RESUME_QUERY.search(query) and not focused else [])
        if focused:
            quote = focused
            located.add(row['id'])
        elif certificates and not re.search(r'第\s*\d+\s*页|图\s*\d+', query):
            blocks = []
            for _, _, block in certificates:
                if len(block) + sum(len(b) + 3 for b in blocks) <= 1700 and permitted(block):
                    blocks.append(block)
            if not blocks:
                continue
            quote = '\n…\n'.join(blocks)
        elif len(lines) <= 9 and len(short) <= 620 and permitted(short):
            quote = short
        else:
            chosen = []
            for _, _, start, passage in sorted(passages, key=lambda item: (-item[0], item[2])):
                if len(chosen) >= 3:
                    break
                if any(abs(start - other) < 3 for other, _ in chosen):
                    continue
                chosen.append((start, passage))
            quote = '\n…\n'.join(passage for _, passage in sorted(chosen))[:1700]
        if not permitted(quote):
            continue
        source = {key: row[key] for key in ('id', 'title', 'kind', 'filename', 'version')}
        score = title_score + 2 * best + 2 * (row['kind'] == target) + 8 * bool(focused)
        if related:
            score += related[0]
        matches.append((score, {**source, 'quote': quote}))
    ordered = [source for _, source in sorted(matches, key=lambda item: -item[0])]
    # Preserve explicit file requests, deadline reconciliation and eligibility
    # evidence. Reorder only open-ended, authorized retrieval candidates.
    if (expand and ordered and not located and not target and not include_awards
            and not any(len(s['title']) >= 2 and s['title'] in query for s in ordered)
            and rerank.enabled() and semantic.encoder()):
        positions = rerank.order(query, [s['quote'] for s in ordered[:rerank.LIMIT]])
        if positions is not None:
            ordered = [ordered[i] for i in positions]
    if include_awards:
        # Keep both kinds of evidence when eligibility depends on the applicant and the notice.
        awards = [source for source in ordered if source['kind'] == 'award']
        notices = [source for source in ordered if source['kind'] != 'award']
        selected = {source['id'] for source in [*awards[:2], *notices[:3]]}
        ordered = [source for source in ordered if source['id'] in selected] + [
            source for source in ordered if source['id'] not in selected
        ]
    return ordered[:5]


_YEAR = r'(20\d{2})\s*(?:年|[-/.])\s*'
_MONTH_DAY_TIME = (r'(\d{1,2})\s*(?:月|[-/.])\s*(\d{1,2})(?:\s*[日号])?'
                   r'(?:[ \t]*[（(][ \t]*(?:周|星期|礼拜)[一二三四五六日天][ \t]*[）)])?'
                   r'(?:\s*(?:T\s*)?(?:(早上|上午|中午|下午|晚上)\s*)?(\d{1,2})\s*[:：时点]\s*(\d{1,2}|半)?(?:\s*分)?)?'
                   r'(?!\d)')
DATE_TEXT = re.compile(_YEAR + _MONTH_DAY_TIME)
# Only consider an abbreviated date with an explicit 月, never a score or a ratio.
DEADLINE_DATE = re.compile(r'(?<!\d)(?:' + _YEAR + r'|(?=\d{1,2}\s*月))' + _MONTH_DAY_TIME)
EVENT_STAGE = {
    '报名': re.compile(r'报名(?!费|表|材料|结果|名单|人数)|申报(?!材料|结果)|注册(?!费)'),
    '作品提交': re.compile(r'提交|上传|交付|交件|交稿|递交|(?:作品|材料)截止'),
    '比赛': re.compile(r'比赛|竞赛|赛程|答辩'),
}
END_MARKER = re.compile(r'截止|截至|结束|为止')
DEADLINE_EXTENSION = re.compile(r'延长至|延期至|顺延至|推迟至|延至')
DEADLINE_REVISION = re.compile(DEADLINE_EXTENSION.pattern + r'|(?:调整|改|变更|更正)[为至]|提前至')
DEADLINE_CHANGE = r'(?:(?:现已?|已|将|统一)[ \t]*)?(?:' + DEADLINE_REVISION.pattern + r')[ \t]*'
_REPLACED_DATE = re.compile(DEADLINE_DATE.pattern + r'[ \t]*(?:[（(]北京时间[）)][ \t]*)?(?:[，,。；;][ \t]*)?'
                            r'(?P<change>' + DEADLINE_CHANGE + r')(?=20\d{2}\s*[年./-]|\d{1,2}\s*月)')
_NEXT_STAGE = re.compile(r'\s*(?:初赛|复赛|决赛|校赛|省赛|国赛|全国赛|校内)?'
                         r'(?:(?:作品|材料)(?:提交|上传|截止)|报名|注册|申报|提交|上传)')
_RANGE_GAP = re.compile(r'至|到|截至|[~～—–-]|[，,]\s*截[至止](?:时间|日期)?[为：:]?')
_SAME_MONTH_RANGE = re.compile(r'(?<!\d)(\d{1,2}[ \t]*月)[ \t]*\d{1,2}[ \t]*[日号][ \t]*'
                               r'(?:至|到|[~～—–-])[ \t]*(?=\d{1,2}[ \t]*[日号])')
_BEFORE_ACTION = re.compile(r'\s*(?:之|以)?前\s*(?:(?:在|通过|登录)\w{0,12}(?:平台|官网|系统))?'
                            r'(?:完成|办理|进行)?(?:线上|网上|在线)?'
                            r'(?:报名(?!费|材料|结果|名单|人数|开始|开放)|注册(?!费)|申报(?!结果)|提交|上传|递交|交稿|交件|作品(?:提交|上传))')
EDITION = re.compile(r'(?<!\d)20\d{2}(?!\d)|第[0-9一二三四五六七八九十百]+届')
TOPIC_FRAMING = re.compile(r'关于(?:举办|开展|公布|组织|参加|启动)?|报名时间|作品材料|作品|材料|申报|赛事|大赛|'
                           r'组织|开展|举办|发布|公告|延期|官方|安排|多少|几天|何时|参赛|还剩|还有|倒计时|截止到|'
                           r'哪一天|哪一日|更新版|更新|参加|请问|活动名称')


def _topic_key(value):
    value = DATE_TEXT.sub(' ', unicodedata.normalize('NFKC', value).lower())
    value = EDITION.sub(' ', value)
    value = re.sub(r'(?:关于)?(?:更正|勘误|修正|修订|补充|延期|变更|调整|改期|推迟|延长)(?:通知|公告|说明|通告)?|'
                   r'分别|各是|是哪一天|交作品|交件|交稿|最晚|报名表|请于|何时|哪一天', ' ', value)
    value = TOPIC_FRAMING.sub(' ', QUERY_FILLER.sub(' ', value))
    return ''.join(word for word in WORD_RE.findall(value) if len(word) >= 2)


def _deadline_sources(query, evidence):
    notices = [item for item in evidence if item['kind'] == 'notice']
    topic = _topic_key(query)
    if not topic:
        from notice_updates import identity
        return notices if len({identity(n) for n in notices}) == 1 else []

    editions = set(EDITION.findall(query))
    candidates = []
    for source in notices:
        title, filename = source['title'], PurePath(source['filename']).stem
        first_line = next((line for line in source['quote'].splitlines() if line.strip() and
                           not re.fullmatch(r'【第\s*\d+\s*页】', line.strip())), '')
        described_editions = set(EDITION.findall(title + ' ' + filename + ' ' + first_line))
        if editions - described_editions:
            continue
        title_key = _topic_key(title) or _topic_key(filename)
        rows = attachment_layout.rows_for_query(query, source['quote'])
        if rows:
            candidates.append((topic, {**source, 'quote': '\n…\n'.join(rows)}))
        elif topic in title_key:
            candidates.append((title_key, source))
        elif not title_key or title_key in ('扫描件', '附件', '竞赛资料', '原文'):
            first_topic = _topic_key(first_line)
            if topic in first_topic:
                candidates.append((first_topic, source))

    direct = [source for source_topic, source in candidates if source_topic == topic]
    if direct:
        return direct
    if len({source_topic for source_topic, _ in candidates}) == 1:
        return [source for _, source in candidates]
    return []


def _requested_stages(query):
    stages = set()
    if re.search(r'报名|申报|注册', query):
        stages.add('报名')
    if re.search(r'提交(?!报名表)|交稿|交件|交作品|材料截止|作品截止', query):
        stages.add('作品提交')
    if re.search(r'(?:比赛|竞赛|赛事|答辩)(?:本身|整体|什么时候|何时|哪天)?结束|赛程截止', query):
        stages.add('比赛')
    return stages


def expand_date_range(text):
    """Expand 3月1日至10日 for matching only. Never rewrite the source quote."""
    return _SAME_MONTH_RANGE.sub(r'\g<0>\g<1>', text)


def normalize_deadline_changes(text):
    """Match on the replacement date only, leaving other stages and source offsets intact."""
    if not DEADLINE_REVISION.search(text):
        return text
    return _REPLACED_DATE.sub(r'\g<change>', text)


def _deadline_stage(text):
    """Identify the action in one deadline clause, shared with source comparison."""
    text = ''.join(text.split())
    if re.search(r'(?:提交|上传|递交)(?:电子版)?报名表|报名表(?:提交|上传|递交)', text):
        return '报名'
    if re.search(r'作品(?:上传|提交)|(?:上传|提交)(?:参赛)?作品', text):
        return '作品提交'
    text = re.sub(r'(?:报名|申报|注册)(?:成功|完成|通过)?[以之]?后', '', text)
    return next((name for name, pattern in EVENT_STAGE.items() if pattern.search(text)), None)


def _deadline_day(match, previous_day):
    year, month, day = match.group(1, 2, 3)
    if not year and not previous_day:
        return None
    try:
        value = date(int(year) if year else previous_day.year, int(month), int(day))
    except ValueError:
        return None
    # Do not infer a rollover into another year.
    return None if not year and value < previous_day else value


def _deadline_clauses(line):
    for sentence in re.split(r'[；;。|｜]', line):
        start = 0
        dates = DEADLINE_DATE.finditer(sentence)
        previous = next(dates, None)
        # Split only between dated actions. Keep “报名成功后，请于…” together
        # and retain the shared stage in “报名开始…，截止时间为…”.
        for current in dates:
            gap = sentence[previous.end():current.start()]
            separator = re.search(r'[，,、]|并(?=于\s*$)', gap)
            if separator and not _RANGE_GAP.fullmatch(gap.strip()):
                end = previous.end() + separator.start()
                yield sentence[start:end]
                start = end + 1
            elif _NEXT_STAGE.match(gap):
                # OCR may remove the only space between 日 and 作品提交截止.
                yield sentence[start:previous.end()]
                start = previous.end()
            previous = current
        yield sentence[start:]


def _deadline_entries(quote):
    # Also recognize dates from earlier OCR imports without rewriting stored quotations.
    quote = expand_date_range(normalize_ocr(quote))
    lines = [line.strip() for line in quote.splitlines() if line.strip()]
    anchor = None
    for index, line in enumerate(lines):
        preceding = lines[index - 1] if index else ''
        previous_label = END_MARKER.search(preceding) and not DEADLINE_DATE.search(preceding)
        for clause in _deadline_clauses(normalize_deadline_changes(line)):
            if not clause.strip():
                continue
            # Only consecutive deadlines can share a year. A redacted line breaks continuity.
            previous_day, anchor = anchor, None
            found = list(DEADLINE_DATE.finditer(clause))
            if not found or len(found) > 2:
                continue
            stage = _deadline_stage(clause)
            context = preceding + ' ' + clause if previous_label and not stage else clause
            if re.search(r'暂定|待定|另行通知|预计', context):
                continue
            selected = found[-1]
            if len(found) == 2:
                gap = clause[found[0].end():selected.start()].strip()
                if not _RANGE_GAP.fullmatch(gap):
                    continue
                previous_day = _deadline_day(found[0], previous_day)
                if not previous_day or not (stage or END_MARKER.search(context)):
                    continue
            elif not END_MARKER.search(context) and not (
                    stage and DEADLINE_REVISION.search(clause) and not re.search('开始|开放|启动|开启|起始', clause)):
                action = clause[selected.end():]
                if not _BEFORE_ACTION.match(action):
                    continue
                stage = _deadline_stage(action)
            calendar_day = _deadline_day(selected, previous_day)
            if not calendar_day or (len(found) == 2 and calendar_day < previous_day):
                continue
            period, hour, minute = selected.group(4, 5, 6)
            time = ''
            if hour is not None:
                if minute == '半' and not re.search(r'[时点]\s*半', selected[0]):
                    continue
                hours, minutes = int(hour), 30 if minute == '半' else int(minute or 0)
                if period in ('中午', '下午', '晚上') and 1 <= hours < 12:
                    hours += 12
                if hours > 24 or minutes > 59 or (hours == 24 and minutes != 0):
                    continue
                time = f' {hours:02d}:{minutes:02d}'
            anchor = calendar_day
            yield stage or _deadline_stage(context) or '截止', calendar_day, time


def registration_closed(excerpt, now):
    deadlines = {(day, time) for stage, day, time in _deadline_entries(excerpt) if stage == '报名'}
    if len(deadlines) != 1:
        return False
    day, time = deadlines.pop()
    return day < now.date() or (day == now.date() and bool(time) and time.strip() < now.strftime('%H:%M'))


def layout_answer(query, evidence):
    return attachment_layout.exact_answer(query, evidence)


def deadline_answer(query, evidence, today):
    """Return verified day counts when an uploaded notice has explicit dated deadlines."""
    if not DEADLINE_QUERY.search(query):
        return None
    from notice_updates import answer
    return answer(query, evidence, today)
