"""Local, read-only neighbourhoods. No extracted terms survive their sources."""

from collections import defaultdict
from itertools import islice
import re
import unicodedata

import knowledge


_LIMIT = 72  # recent documents and recent memories, independently
_SAMPLE = 4000
_NOISE = re.compile(
    r'【第\s*\d+\s*页】|报名(?:时间|截止)?|截止(?:日期|时间)?|作品提交|提交作品|申请材料|'
    r'获奖证书|竞赛通知|本通知|特别说明|本文件|此证明|仅供|虚构|测试|通知|以下|公布|'
    r'我的目标是|我喜欢|我计划|我希望|我准备|我正在|我想|我在|我只|可以|一个|参加|资料|'
    r'日期|时间|要求|提醒|已经|目前|需要|相关|我们|这个|关于|学院官网|的|是|了|和'
)
_GENERIC = {
    '大学生', '一等奖', '二等奖', '三等奖', '同学们', '在校生', '本科生', '专业类', '学生处',
    '本次竞赛', '本次比赛', '全国大学生', '工作日', '星期六', '星期日', '星期天',
    'pdf', 'txt', 'docx', 'jpg', 'png', 'webp', 'http', 'https', 'www', 'com', 'edu',
    'the', 'and', 'for', 'this', 'from', 'with',
}
_WORD = re.compile(r'[a-z][a-z0-9+#.-]{1,31}|[\u3400-\u9fff]{3,}', re.I)


def _terms(text):
    """Use literal shared phrases, never treat co-occurrence as a factual claim."""
    text = unicodedata.normalize('NFKC', text).lower()
    for match in _WORD.finditer(_NOISE.sub(' ', text)):
        word = match.group().rstrip('.-')
        if word.isascii():
            if word not in _GENERIC and (len(word) >= 3 or word in {'ai', 'ui', 'c#'}):
                yield word
            continue
        for size in range(min(10, len(word)), 2, -1):
            for offset in range(len(word) - size + 1):
                phrase = word[offset:offset + size]
                if phrase not in _GENERIC:
                    yield phrase


def _relations(materials):
    # Keep the graph small even when every document has the same notice boilerplate.
    terms = defaultdict(list)
    sources = defaultdict(list)
    for key, (text, source) in materials.items():
        if source:
            sources[source].append(key)
        for term in dict.fromkeys(islice(_terms(text), 1600)):
            terms[term].append(key)
    pairs = {}

    def join(keys, reason):
        for pos, key in enumerate(keys):
            for other in keys[:pos]:
                pairs.setdefault((other, key), reason)

    for keys in sources.values():
        join(keys, '出自同一条消息')
    # Prefer the longest, most specific overlap. Very common phrases add little
    # evidence and can turn a library of notices into an unreadable clique.
    shared = [term for term, keys in terms.items() if 1 < len(keys) <= 16]
    for term in sorted(shared, key=lambda t: (-len(t), len(terms[t]), t)):
        join(terms[term], '都提到“' + term + '”')
    return [{'from': pair[0], 'to': pair[1], 'reason': reason} for pair, reason in pairs.items()]


def build(c, who, bid, memories, permitted):
    nodes, materials = [], {}
    limited = False

    def safe(text):
        return not knowledge.PRIVATE_FILE_TEXT.search(text) and permitted(text)

    def add(kind, identifier, title, text, source=None):
        key = f'{kind}/{identifier}'
        nodes.append({'key': key, 'kind': kind, 'id': identifier,
                      'title': title, 'excerpt': text[:128]})
        materials[key] = ((title + '\n' if title != text else '') + text, source)

    school = knowledge.school(c, who, bid)
    if school['name'] and safe(school['name']):
        add('school', bid, school['name'], school['name'])
    files = c.execute('''SELECT id,title,filename,kind,substr(text,1,?) AS sample
        FROM knowledge_files WHERE owner=? AND bid=? AND status='ready'
        ORDER BY updated DESC,rowid DESC LIMIT ?''', (_SAMPLE, who, bid, _LIMIT + 1))
    for i, row in enumerate(files):
        if i == _LIMIT:
            limited = True
            break
        if not safe(row['title']) or not safe(row['filename']):
            continue
        body = '\n'.join(line.strip() for line in row['sample'].splitlines() if line.strip() and safe(line))
        if body:
            add(row['kind'], row['id'], row['title'], body)

    count = 0
    for m in memories:
        if (m['owner'] != who or m['bid'] != bid or m['status'] != 'active'
                or not safe(m['content']) or not safe(m['sourceMessage']['text'])):
            continue
        if count >= _LIMIT:
            limited = True
            break
        count += 1
        add('memory', m['id'], m['content'], m['content'], m['source'])
    return {'nodes': nodes, 'edges': _relations(materials), 'limited': limited}
