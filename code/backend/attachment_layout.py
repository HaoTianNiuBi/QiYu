"""Read visible table rows and certificate fields using layout, without a model.

All coordinates use a top-left origin. Only reconstruct a row with a recognized
header, unambiguous column assignments and the original value in every cell.
"""
from dataclasses import dataclass
import math
import re
from statistics import median

from attachment_images import normalize_ocr

# Ordinary paragraphs and ambiguous column arrangements retain a literal fallback.
_HEADER = re.compile(r'序号|编号|项目(?:名称)?|(?:赛事|赛项)(?:名称)?|竞赛(?:名称)?|比赛(?:名称)?|'
                     r'活动(?:名称)?|组别|赛道|阶段|类别|内容|名称|(?:报名|申报|作品提交|作品|提交|交件|交稿|材料提交)'
                     r'(?:时间|截止(?:时间|日期)?|期限|开始(?:时间)?|方式|要求)|'
                     r'(?:参赛|报名)?(?:对象|条件|资格|年级)|(?:每队|组队|团队|参赛|队伍)?人数(?:上限)?|'
                     r'(?:活动|比赛|竞赛)?(?:地点|日期|时间|方式|形式)|截止(?:时间|日期)?|备注|'
                     r'获奖项目|获奖人|姓名|单位|等级|奖项(?:等级)?|获奖等级|颁发单位|获奖时间|成绩|分数|证书名称')
_TITLE = re.compile(r'获奖(?:项目|人|作品|等级|时间|名称|单位)|奖励等级|奖项(?:等级)?|竞赛名称|比赛名称|'
                    r'证书(?:名称|编号|等级)|项目(?:名称)?|作品(?:名称)?|获奖者|(?:颁发|发证|授予|颁奖)(?:机构|单位|时间|日期)|'
                    r'组别|姓名|等级|成绩|发证机关|学号|专业|参赛队伍|签发日期')
_TABLE_TOPIC = re.compile(r'^(?:【表格】)?(?:序号：[^；]*；)?(?:赛项|赛事|竞赛|比赛|项目|活动)(?:名称)?：([^；\n]+)')
_CAPTION = re.compile(r'附件|图\s*[一二三四五六七八九十\d]|奖状|凭证|证书|照片|证明|示意图|截图|图表')
MAX_BOXES = 16000


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    right: float
    bottom: float
    text: str

    @property
    def mid(self):
        return (self.y + self.bottom) / 2

    @property
    def height(self):
        return self.bottom - self.y


def _join(tokens):
    pieces = []
    last = None
    for t in tokens:
        if last:
            gap = t.x - last.right
            if gap > .16 * min(t.height, last.height) or (
                    last.text[-1:].isascii() and t.text[:1].isascii() and
                    len(t.text) > 1 and len(last.text) > 1):
                pieces.append(' ')
        last = t
        pieces.append(t.text)
    return Box(tokens[0].x, min(t.y for t in tokens), max(t.right for t in tokens),
               max(t.bottom for t in tokens), normalize_ocr(''.join(pieces)).strip())


def visual_rows(boxes):
    if not boxes or len(boxes) > MAX_BOXES:
        return []
    boxes = [b for b in boxes if b.text.strip() and b.height > 0 and b.right > b.x and
             math.isfinite(b.x + b.y + b.right + b.bottom)]
    if not boxes:
        return []
    normal = max(1, median(b.height for b in boxes))
    lines = []
    for token in sorted(boxes, key=lambda b: (b.mid, b.x)):
        if not lines or token.mid - lines[-1][0].mid > max(normal, token.height) * .58:
            lines.append([token])
        else:
            lines[-1].append(token)
    cells = []
    for line in lines:
        parts = []
        for token in sorted(line, key=lambda b: b.x):
            if not parts or token.x - parts[-1][-1].right > 1.1 * normal:
                parts.append([token])
            else:
                parts[-1].append(token)
        cells.append([_join(part) for part in parts])
    return cells


def _label(value):
    return re.sub(r'\s+', '', value).rstrip(':：')


def _headers(values):
    return (2 <= len(values) <= 16 and len(set(values)) == len(values) and
            sum(bool(_HEADER.fullmatch(_label(v))) for v in values) >= max(2, len(values)-1)
            and all(0 < len(v) <= 22 for v in values))


def _row(headers, values):
    pairs = []
    for label, item in zip(headers, values):
        if not item:
            continue
        # The line between two printed counts is sometimes recognized as the Han 一.
        if '人数' in label and re.fullmatch(r'\d{1,2}\s+(一|-)\s+\d{1,2}\s*人', item):
            item = re.sub(r'\s+(一|-)\s+', '-', item)
        pairs.append(_label(label) + '：' + item)
    return '；'.join(pairs)


def _pair(values):
    return (len(values) in (2, 4, 6, 8) and all(
        _TITLE.fullmatch(_label(values[i])) and values[i+1] for i in range(0, len(values), 2)))


def _aligned(header, row):
    if not 2 <= len(row) <= len(header):
        return None
    # Compare left edges and centers for left-aligned and centered columns.
    indices = []
    for cell in row:
        costs = [min(abs(h.x-cell.x), abs((h.x+h.right-cell.x-cell.right)/2)) for h in header]
        winner = min(range(len(costs)), key=costs.__getitem__)
        if costs[winner] > max(cell.height * 2.2, (cell.right-cell.x) * .45):
            return None
        if indices and indices[-1] >= winner:
            return None
        indices.append(winner)
    return indices


def render(rows, fallback):
    """Avoid changing normal paragraphs if no reliable structure was detected."""
    header, previous = None, None
    rendered, matched = [], False
    for row in rows:
        values = [c.text for c in row]
        if previous and row[0].mid - previous.mid > max(row[0].height, previous.height) * 6:
            header = None
        previous = row[0]
        if _headers(values):
            header = row
            rendered.append(' ｜ '.join(values))
            continue
        if header:
            indices = _aligned(header, row)
            if indices is not None:
                rendered.append(_row([header[i].text for i in indices], values))
                matched = True
                continue
            header = None
        if _pair(values):
            rendered.append(_row(values[::2], values[1::2]))
            matched = True
        else:
            rendered.append(' ｜ '.join(values))
    return '\n'.join(rendered) if matched else fallback


def caption(rows, region, height):
    """Use a nearby caption above a single column, never a distant paragraph."""
    x, _, right, upper = region
    candidates = [cell for row in rows for cell in row if
                  0 <= height - upper - cell.bottom <= min(height * .12, 4 * cell.height) and
                  x - cell.height <= cell.x and cell.right <= right + cell.height and
                  len(cell.text) <= 55 and _CAPTION.search(cell.text)]
    if not candidates:
        return ''
    last = max(candidates, key=lambda c: c.bottom)
    return last.text if sum(abs(c.mid - last.mid) < last.height / 2 for c in candidates) == 1 else ''


def rows_for_query(question, text):
    """Return only matching table lines. Empty means no reliable row match."""
    matches = []
    group = re.findall(r'(?:[甲乙丙丁A-Za-z0-9]|开放|专业|本科|研究生|高职|专科|创意|创新)组', question)
    for line in text.splitlines():
        hit = _TABLE_TOPIC.search(line)
        if hit and len(hit[1]) > 1 and hit[1] in question and (not group or
                any(('组别：' + label) in line for label in group)):
            matches.append(line)
    return matches


def tsv(text, *, windows=False):
    """Read word boxes from Windows.Media.Ocr or a Tesseract TSV response."""
    if text.strip() == 'QY1' and windows:
        return ''
    if not text.startswith('QY1\n' if windows else 'level\t'):
        return normalize_ocr(text)
    lines = {}
    cells = []
    for row in text.splitlines()[1:]:
        fields = row.split('\t', 5 if windows else 11)
        if windows and len(fields) == 6:
            group, *coords, value = fields
        elif not windows and len(fields) == 12 and fields[0] == '5':
            group, coords, value = tuple(fields[1:5]), fields[6:10], fields[-1]
        else:
            continue
        if not value.strip():
            continue
        lines.setdefault(group, []).append(value)
        try:
            x, y, width, height = map(float, coords)
            cells.append(Box(x, y, x+width, y+height, value))
        except ValueError:
            continue
    literal = normalize_ocr('\n'.join(' '.join(words) for words in lines.values()))
    return render(visual_rows(cells), literal)


def polygons(lines):
    """RapidOCR uses four corners per block, in image coordinates."""
    items = [row for row in lines if row[1]]
    fallback = normalize_ocr('\n'.join(row[1] for row in items))
    boxes = []
    for row in items:
        if row[0] is None or len(row[0]) != 4:
            return fallback
        xs, ys = zip(*row[0])
        boxes.append(Box(min(xs), min(ys), max(xs), max(ys), row[1]))
    return render(visual_rows(boxes), fallback)


def word_document(root, ns):
    """Follow explicit Word grid spans and vertical merges. Never infer a missing value."""
    def paragraph(element):
        return ''.join(node.text or '' for node in element.iter(ns + 't'))

    def cells(row, carried):
        result, following = [], {}
        offset = row.find(ns+'trPr/'+ns+'gridBefore')
        if offset is not None:
            result.extend([''] * min(64, max(0, int(offset.get(ns+'val', '0')))))
        for cell in row.findall(ns + 'tc'):
            col = len(result)
            more = cell.find(ns+'tcPr/'+ns+'gridSpan')
            width = 1 if more is None else max(1, min(64, int(more.get(ns+'val', '1'))))
            content = ' '.join(word for word in
                               (paragraph(p).strip() for p in cell.iter(ns + 'p')) if word)
            merge = cell.find(ns+'tcPr/'+ns+'vMerge')
            if merge is not None:
                if merge.get(ns+'val', 'continue') == 'continue' and not content:
                    content = carried.get((col, width), '')
                following[col, width] = content
            result.extend([content] + [''] * (width-1))
        return result, following

    def table(element):
        carried = {}
        heads = None
        for row in element.findall(ns + 'tr'):
            values, carried = cells(row, carried)
            if _headers(values):
                heads = values
                yield ' ｜ '.join(values)
            elif heads and len(heads) == len(values) and sum(bool(v) for v in values) >= 2:
                yield _row(heads, values)
            elif _pair(values):
                yield _row(values[::2], values[1::2])
            else:
                yield ' ｜ '.join(v for v in values if v)

    def blocks(node):
        if node.tag == ns+'p':
            yield paragraph(node)
        elif node.tag == ns+'tbl':
            yield from table(node)
        else:
            for element in node:
                yield from blocks(element)

    return '\n'.join(blocks(root))


def row_name(line):
    event = _TABLE_TOPIC.search(line)
    if not event:
        return ''
    group = re.search(r'；组别：([^；\n]+)', line)
    return event[1] + (' · ' + group[1] if group else '')


_PAGE = re.compile(r'(?m)^【第\s*(\d+)\s*页】$')


_PROJECT = re.compile(r'(?:获奖项目|项目名称|作品名称|获奖作品)[:：]([^；;\n]{2,55})(?=[；;\n]|$)')
_PRIZE = re.compile(r'(?:奖项等级|获奖等级|奖励等级|奖项)[:：]([^；;\n]{1,50})')


def certificates(text):
    """Keep an identified project with its prize, issuer and original page."""
    page = ''
    for part in re.split(r'(?m)(?=^【第\s*\d+\s*页】|^【图\s*\d+)', text):
        if marker := _PAGE.match(part):
            page = marker[0] + '\n'
        figure = re.match(r'【图\s*\d+[^】\n]*】', part)
        prefix = page + (figure[0] + '\n' if figure else '')
        projects = list(_PROJECT.finditer(part))
        for index, project in enumerate(projects):
            end = projects[index + 1].start() if index + 1 < len(projects) else len(part)
            block = part[project.start():end]
            prizes = _PRIZE.findall(block)
            if len(prizes) == 1:
                fields = [line for line in block.splitlines() if re.search(
                    r'^(?:获奖项目|项目名称|作品名称|获奖作品|奖项等级|获奖等级|奖励等级|奖项|颁发单位|发证机关|发证单位|颁奖单位)[:：]', line)]
                yield project[1].strip(), prizes[0].strip(), prefix + '\n'.join(fields)


def focus(question, text):
    """Keep page numbers when extracting one authorized row or illustration."""
    requested = re.search(r'第\s*(\d+)\s*页', question)
    figures = set(re.findall(r'图\s*(\d+)', question))
    pages = list(_PAGE.finditer(text))
    sections = [(marker[0], marker[1], text[marker.end():(
        pages[n+1].start() if n+1 < len(pages) else len(text))]) for n, marker in enumerate(pages)]
    matches, chosen = [], []
    for marker, page, part in sections or [('', '', text)]:
        if requested and requested[1] != page:
            continue
        rows = rows_for_query(question, part)
        prefix = marker + '\n' if marker else ''
        if rows:
            matches.append(prefix + '\n…\n'.join(rows))
            continue
        for block in re.split(r'(?m)(?=^【图\s*\d+)', part.strip()):
            if not block:
                continue
            project = re.search(r'(?:获奖项目|项目名称|作品名称|获奖作品)：([^；\n]+)', block)
            caption = re.match(r'【图\s*(\d+)(?:\s*·\s*([^】]+))?】', block)
            if figures and (not caption or caption[1] not in figures):
                continue
            if project and 2 <= len(project[1]) <= 55 and project[1] in question:
                chosen.append(prefix + block.strip())
            elif caption and (figures or any(phrase in question for phrase in re.findall(
                    r'附件[一二三四五六七八九十\d]+|初赛|决赛|复赛|校赛|省赛', caption[2] or ''))):
                chosen.append(prefix + block.strip())
    if matches:
        return '\n…\n'.join(matches)[:1600]
    return chosen[0][:1600] if len(chosen) == 1 else ''


def exact_answer(question, sources):
    """Answer unambiguous layout facts by copying the matched line, not free text."""
    if re.search('对比|推荐|简历|报名时间|报名截止|自我介绍|制定计划|做计划|分析|建议|合适|能否|怎么|条件|写一', question):
        return None
    if re.search('什么奖|几等奖|哪个奖|获奖等级|奖项|奖级|什么等级|奖状|得的奖|什么名次', question):
        target = r'奖项等级|奖项|奖励等级|获奖等级'
    elif re.search('颁发|发证|颁奖|谁颁', question):
        target = r'颁发单位|颁奖单位|发证机关|发证单位|颁发机构'
    elif re.search('组队|几人|多少人|人数|几个人', question):
        target = r'组队人数|每队人数|团队人数|人数上限|参赛人数'
    else:
        return None
    matches = []
    for source in sources:
        quote = source['quote']
        if '；' not in quote and not re.search('获奖项目|证书|奖项等级|获奖等级', quote):
            continue
        fields = re.findall(r'(?:^|；)((?:' + target + r')：[^；\n]{1,72})(?=$|；)', quote, re.M)
        if len(fields) != 1:
            continue
        key = re.search(r'(?:赛项名称|获奖项目|项目名称|作品名称|获奖作品|赛项)：([^；\n]+)', quote)
        explicit = key and key[1] in question
        if not explicit and source['title'] not in question and not focus(question, quote):
            continue
        if key and not explicit and '【图' not in quote and re.search(r'[\u4e00-\u9fff]{2}杯', question):
            continue
        matches.append((source, fields[0], key[1] if key else ''))
    if len(matches) != 1:
        return None
    source, value, subject = matches[0]
    prefix = f'「{subject}」' if subject else ''
    return {'knowledgeSources': [source], 'text': f'《{source["title"]}》中，{prefix}{value}。'}
