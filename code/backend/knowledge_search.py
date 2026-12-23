"""Local, literal searches of approved text. Only one original excerpt per file."""
import re
from typing import Annotated, Literal

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

import agenda_dates
import knowledge
import semantic_retrieval
import semantic_rerank
from knowledge_compare import _BREAK, _LINE, _PAGE, _fold


class Search(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    kind: Literal['notice', 'award', 'other'] | None = None
    fileId: str | None = Field(default=None, min_length=1, max_length=80)
    index: int = Field(default=0, ge=0, le=knowledge.MAX_TEXT_CHARS)


def _units(text):
    return len(text.encode('utf-16-le')) // 2


def _spans(text, needle):
    """Translate matches back to the original, retaining OCR spaces and ligatures."""
    compact = _fold(text)
    if needle not in compact:
        return
    positions = range(len(text))
    if len(compact) != len(text) or re.search(r'\s', text):
        parts = [_fold(char) for char in text]
        positions = [i for i, part in enumerate(parts) for _ in part]
        compact = ''.join(parts)
    pos = 0
    while (start := compact.find(needle, pos)) >= 0:
        pos = start + len(needle)
        left, end = positions[start], positions[pos - 1] + 1
        # A single ligature can expand to multiple matching letters.
        while pos < len(compact) and positions[pos] < end:
            pos += 1
        if end - left <= 240:
            yield left, end


def _label(text, needle):
    for start, end in _spans(text, needle):
        return [_units(text[:start]), _units(text[start:end])]
    return None


def _blocks(text, safe):
    """Keep a split deadline label and its date together, never across a page or hidden line."""
    lines = _LINE.finditer(text)
    line = next(lines, None)
    while line:
        start, end = line.span()
        following = next(lines, None)
        if (following and following.start() - start < 72
                and re.search(r'截[止至](?:时间|日期)?:?$', _fold(line.group()))
                and knowledge.DEADLINE_DATE.match(knowledge.normalize_ocr(following.group()[:90]).lstrip())
                and safe(line.group()) and safe(following.group())):
            end = following.end()
            following = next(lines, None)
        yield start, end
        line = following


def _excerpt(text, left, right, start, end, page):
    # Use the same sentence boundaries as comparison, including corrections.
    for boundary in _BREAK.finditer(text, left, right):
        if boundary.end() <= start:
            left = boundary.end()
        elif boundary.end() >= end:
            right = boundary.end()
            break
    while left < start and text[left].isspace():
        left += 1
    while right > end and text[right - 1].isspace():
        right -= 1
    complete = right - left <= 240
    if not complete:
        left = max(left, min(right - 240, (start + end - 240) // 2))
        right = left + 240
    quote = text[left:right]
    return {'quote': quote, 'page': page, 'offset': _units(text[:left]),
            'start': _units(text[left:start]), 'length': _units(text[start:end]),
            'canSchedule': complete and agenda_dates.can_schedule([quote])}


def _body(text, needle, index, is_pdf, safe):
    page = 1 if is_pdf else None
    count, hit = 0, None
    for left, right in _blocks(text, safe):
        value = text[left:right]
        marker = _PAGE.fullmatch(value.strip())
        if marker:
            page = int(marker[1])
            continue
        for i, (start, end) in enumerate(_spans(value, needle)):
            if i == 0 and not safe(value):
                break
            if count == index:
                hit = _excerpt(text, left, right, left + start, left + end, page)
            count += 1
    return count, hit


def _search(c, who, bid, body, permitted):
    needle = _fold(body.query)
    if not needle:
        raise HTTPException(422, '请输入搜索词')
    query = '''SELECT id,title,filename,version,mime,
                      CASE WHEN status='ready' THEN text ELSE '' END AS body
               FROM knowledge_files WHERE owner=? AND bid=?'''
    params = [who, bid]
    if body.kind:
        query += ' AND kind=?'
        params.append(body.kind)
    if body.fileId:
        query += ' AND id=?'
        params.append(body.fileId)
    titles, content = [], []
    candidates = []
    for row in c.execute(query + ' ORDER BY updated DESC,id', params):
        if not permitted(row['title']) or not permitted(row['filename']):
            continue
        candidates.append(row)
        title = _label(row['title'], needle)
        name = _label(row['filename'], needle)
        count, hit = _body(row['body'], needle, body.index, row['mime'] == 'application/pdf', permitted)
        if not hit and (body.index or not (title or name)):
            continue
        group = titles if title or name else content
        group.append({'id': row['id'], 'version': row['version'], 'titleMatch': title,
                      'filenameMatch': name, 'count': count, 'hit': hit})
    if titles or content or body.index or body.fileId or not semantic_retrieval.should_expand(body.query):
        return titles + content
    return _related(body.query, candidates, permitted)


def _related(query, candidates, permitted):
    positions, documents = {}, []
    for row in candidates:
        page = 1 if row['mime'] == 'application/pdf' else None
        spans = []
        for left, right in _blocks(row['body'], permitted):
            line = row['body'][left:right]
            marker = _PAGE.fullmatch(line.strip())
            if marker:
                page = int(marker[1])
            elif permitted(line):
                positions[row['id'], left] = (page, right)
                spans.append((left, line))
        documents.append((row['id'], spans))
    nearby = semantic_retrieval.best_matches(query, documents)
    lookup = {row['id']: row for row in candidates}
    results = []
    ranked = sorted(nearby.items(), key=lambda item: -item[1][0])[:semantic_rerank.LIMIT]
    if ranked and semantic_rerank.enabled() and semantic_retrieval.encoder():
        order = semantic_rerank.order(query, [item[1][-1] for item in ranked])
        if order is not None:
            ranked = [ranked[i] for i in order]
    for key, (_, left, start, piece) in ranked[:5]:
        row = lookup[key]
        page, right = positions[key, left]
        pos = left + start
        if not permitted(piece):
            continue
        hit = _excerpt(row['body'], left, right, pos, pos+len(piece), page)
        if start or pos+len(piece) < right:
            hit['canSchedule'] = False
        results.append({'id': key, 'version': row['version'], 'titleMatch': None,
                        'filenameMatch': None, 'count': 1, 'hit': hit, 'semantic': True})
    return results


def register(app, planning_scope, permissions, categories):
    @app.post('/api/knowledge/{bid}/search')
    def search(bid: str, request: Request, response: Response, body: Search):
        response.headers['Cache-Control'] = 'private, no-store'
        with planning_scope(request, bid) as (c, who):
            access = permissions(c, who)

            def permitted(text):
                compact = _fold(text)
                if any(not access.get(k, False) for k in categories(compact)):
                    return False
                if compact != text and any(not access.get(k, False) for k in categories(text)):
                    return False
                # Match comparison's whole-line policy. Keep the e-mail detector
                # bounded even on OCR output without any word separators.
                if '@' in compact:
                    return len(compact) <= 320 and not knowledge.PRIVATE_FILE_TEXT.search(compact)
                return not any(knowledge.PRIVATE_FILE_TEXT.search(compact, max(0, i - 8), i + 64)
                               for i in range(0, len(compact), 64))

            return {'items': _search(c, who, bid, body, permitted)}
