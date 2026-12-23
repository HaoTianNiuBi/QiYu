"""Read-only, versioned sources for the agenda editor. Never retain an excerpt."""
from typing import Literal

from fastapi import HTTPException
from pydantic import Field

import agenda_dates
import daily_brief
import knowledge
import knowledge_compare
import page_watch


class Reference(knowledge_compare.Source):
    # Keep the chosen notice deadline separate from the user's editable target.
    originalDue: str | None = Field(default=None, max_length=16)


class FileSource(Reference):
    kind: Literal['file']
    quote: str = Field(min_length=1, max_length=240)
    offset: int = Field(ge=0, le=2 * knowledge.MAX_TEXT_CHARS)


class WatchSource(Reference):
    kind: Literal['watch']


Source = FileSource | WatchSource


def _file(c, who, bid, source, permitted):
    row = c.execute('''SELECT title,filename,version,status,text FROM knowledge_files
                       WHERE owner=? AND bid=? AND id=?''', (who, bid, source.id)).fetchone()
    if not row:
        raise HTTPException(404, '资料不存在或不在当前记忆库')
    text = row['text']
    raw = text.encode('utf-16-le')
    offset = source.offset * 2
    if (row['version'] != source.version or row['status'] != 'ready'
            or not raw.startswith(source.quote.encode('utf-16-le'), offset)):
        raise HTTPException(409, '资料已变化，请重新核对原文。')
    # Check the entire line(s), not just a possibly shortened excerpt. Offsets
    # from the comparison table count JS UTF-16 units, including surrogate pairs.
    start = len(raw[:offset].decode('utf-16-le'))
    end = start + len(source.quote)
    context = text[text.rfind('\n', 0, start) + 1:end] + text[end:].partition('\n')[0]
    if not all(permitted(value) for value in (row['title'], row['filename'], *context.splitlines())):
        raise HTTPException(403, '这段资料含隐私或未授权内容。')
    return row['title'], [source.quote]


def _watch(c, who, bid, source, permitted):
    row = page_watch._get(c, who, bid, source.id, source.version)
    if not row['changed_at'] or row['error']:
        return row['title'], []
    if not permitted(row['title']):
        raise HTTPException(403, '此网页名称含隐私或未授权内容。')
    # Use the same new lines the user can see, never the previous snapshot
    # or content outside the bounded preview. Do not parse cut-off dates.
    _, after, _ = page_watch._difference(row['previous_text'], row['current_text'])
    lines = agenda_dates.changed_lines(after, row['current_text'])
    if any(not permitted(line) for line in lines):
        raise HTTPException(403, '网页变化中含隐私或未授权内容。')
    return row['title'], lines


def drafts(c, who, bid, source, now, allowed):
    check = daily_brief._permitted(c, who, allowed)

    def permitted(text):
        return check(text) and check(knowledge_compare._fold(text))

    read = _file if isinstance(source, FileSource) else _watch
    title, quotes = read(c, who, bid, source, permitted)
    items = agenda_dates.options(title, quotes, now)
    if items and source.kind != 'watch':
        import notice_updates
        # A user may keep several identically titled working notes. Only a
        # distinct bulletin can supersede a specifically selected source.
        sources = notice_updates.authorized(c, who, bid, permitted)
        updates = notice_updates.resolve([row for row in sources if row['id'] == source.id or row['title'] != title])
        items = [item for item in items if not updates.blocked(
            source.id, item['label'].removesuffix('截止'), item.get('dueDay'),
            item.get('deadline', '').partition('T')[2])]
    return items


def recheck(c, who, bid, source, now, allowed):
    if not source:
        return
    options = drafts(c, who, bid, source, now, allowed)
    if not options or (source.originalDue and not any(
            (option.get('deadline') or option.get('dueDay')) == source.originalDue for option in options)):
        raise HTTPException(409, '原文中的截止时间已失效，请重新核对。')
