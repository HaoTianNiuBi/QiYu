"""Conservative, reproducible checks on notices in one library.

A summary or an absent certificate can suggest a follow-up, never prove that
a student is qualified. Only quoted local rules can be checked.
"""
from collections import defaultdict
import re
import unicodedata

import evidence_checks
import attachment_layout as layout
import knowledge as k
import knowledge_impact as impact
import notice_updates as updates

_YEAR = '一二三四五'
_AWARD = re.compile(r'英语[四六]级|CET[- ]?[46]|计算机[一二三四]级|普通话[一二三]级[甲乙]等', re.I)
_RULE = re.compile(r'对象|仅限|只限|资格|条件|要求|需[要持有]|必须|须|限于|每队|成员|组队|年级|大[一二三四五]|不限|在读|专业|全日制|本科|研究生|学籍|在校|仅招|只招|不得|参赛者|参赛选手|须为|面向')
_KEY = re.compile(r'报名|截止|提交|更正|调整|组队|每队|日期|竞赛|比赛|资格|条件|时间|形式|证书|获奖|奖项|等奖|第\s*\d+\s*页')
_NEGATIVE = re.compile(r'未获|未通过|不合格|待考|拟考|未取得|未达|尚未|未报名|取消|作废|过期|失效|样例|样本|模板')
_HIDDEN = '…'


def _parts(doc, lines, question):
    if doc['kind'] == 'notice':
        names = defaultdict(list)
        shared = []
        for line in lines:
            name = layout.row_name(line)
            if name and len(name) <= 100 and '；' in line:
                names[name].append(line)
            elif line == _HIDDEN or (_RULE.search(line) and ' ｜ ' not in line):
                shared.append(line)
        if names:
            # General restrictions still apply. Do not distribute one row's
            # dates, eligibility or group size to another named event.
            relevant = set(layout.rows_for_query(question, '\n'.join(lines)))
            for name, rows in names.items():
                if relevant and not relevant.intersection(rows):
                    continue
                yield {**doc, 'title': name, 'originalTitle': doc['title'],
                       'quote': '\n'.join(rows + shared)}
            return
    yield {**doc, 'quote': '\n'.join(lines)}


def documents(c, who, bid, kind, question, permitted):
    """Rank confirmed material. Keep all revisions of a selected event together."""
    rows = c.execute("""SELECT id,title,filename,kind,text,version FROM knowledge_files
        WHERE owner=? AND bid=? AND kind=? AND status='ready' ORDER BY updated DESC,id""",
                     (who, bid, kind))
    terms = k._words(question)
    groups = defaultdict(list)
    score = {}
    matched = set()
    query = unicodedata.normalize('NFKC', question).lower()
    for row in rows:
        if not all(permitted(row[field]) for field in ('filename', 'title')):
            continue
        lines = [s if permitted(s) else _HIDDEN for s in row['text'].splitlines() if s.strip()]
        if not any(s != _HIDDEN for s in lines):
            continue
        metadata = {key: row[key] for key in ('id', 'title', 'version', 'kind', 'filename')}
        for doc in _parts(metadata, lines, question):
            key = updates.identity(doc) if kind == 'notice' else (doc['id'], ())
            groups[key].append(doc)
            value = 4 * len(terms & k._words(doc['title'])) + len(terms & k._words(doc['quote'][:3000]))
            score[key] = max(score.get(key, 0), value)
            title = unicodedata.normalize('NFKC', doc['title']).lower()
            if kind == 'notice' and ((key[0] and key[0] in query) or title in query or
                                     any(title[i-2:i+1] in query for i, x in enumerate(title) if i >= 2 and x == '杯')):
                matched.add(key)
    choices = [key for key in groups if not matched or key in matched]
    if kind == 'notice' and '杯' in query and not matched:
        return []
    ordered = sorted(choices, key=lambda key: -score[key])
    return [doc for key in ordered[:6] for doc in groups[key]]


def excerpts(docs):
    # One disclosure per real file. Several event cards may point to it.
    collected = {}
    for doc in docs:
        if doc['id'] not in collected:
            collected[doc['id']] = {**doc, 'title': doc.get('originalTitle', doc['title'])}
        else:
            collected[doc['id']]['quote'] += '\n…\n' + doc['quote']
    return [excerpt(item) for item in collected.values()]


def excerpt(doc):
    """Keep original lines visible, including page markers around the hit."""
    quote = doc['quote']
    if len(quote) <= 1250:
        return doc
    lines = quote.splitlines()
    hits = [i for i, line in enumerate(lines) if _KEY.search(line) or _RULE.search(line) or _AWARD.search(line)]
    keep = {0, *hits[:12]}
    selected, previous = [], -1
    for index in sorted(keep):
        line = lines[index]
        if index != previous + 1:
            selected.append(_HIDDEN)
        selected.append(line[:240] + (_HIDDEN if len(line) > 240 else ''))
        previous = index
    if previous < len(lines) - 1:
        selected.append(_HIDDEN)
    return {**doc, 'quote': '\n'.join(selected)}


def _credential(text):
    return re.sub(r'[- ]', '', text.upper()).replace('CET4', '英语四级').replace('CET6', '英语六级')


def _has_award(name, awards):
    for item in awards:
        for clause in re.split(r'[\n。；;]', item['quote']):
            if _NEGATIVE.search(clause) or re.search('报名|培训|要求|须持|申请|备考', clause):
                continue
            if name in _credential(clause) and re.search('证书|合格|获[得颁]|通过|达标', clause):
                return item['title']
    return None


def constraints(documents, awards, year, team):
    """Check supported parts only, leaving free-form or ambiguous rules open."""
    checks = []

    def add(state, label, **rule):
        check = {'state': state, 'label': label, **rule}
        if check not in checks:
            checks.append(check)

    for doc in documents:
        if _HIDDEN in doc['quote'].splitlines():
            add('unknown', '有受限内容，需核对原件')
        for raw in re.split(r'[。；;\n]', doc['quote']):
            clause = evidence_checks._norm(raw)
            if not clause or not _RULE.search(clause):
                continue
            # A correction may explicitly keep the old requirements. If
            # the original is missing, the empty-check fallback still applies.
            if re.fullmatch(r'(?:作品提交时间[与和及、])?(?:其他|其余)?(?:参赛|报名)?(?:条件|资格|要求)(?:均|保持)?(?:不变|照旧|按原通知执行)', clause):
                continue
            recognized = False
            if re.search(r'不限年级|年级不限|面向全校|全校学生均可', clause):
                recognized = True
                add('ok', '年级不限')
            elif re.search(r'大[一二三四五]|[一二三四五]年级', clause):
                recognized = True
                years = [i + 1 for i, n in enumerate(_YEAR) if '大'+n in clause or n+'年级' in clause]
                if (re.search(r'及以上|及以下|至|或|[~—-]|优先|建议|鼓励|例如|(?:含|不含)大|大[一二三四]、[二三四五]', clause)
                        or not re.search(r'限|年级|只允许|仅允许|仅招|不得|不接受|不允许|面向|对象|禁止|必须', clause)):
                    add('unknown', '年级范围需确认')
                else:
                    excluded = bool(evidence_checks._SIGN.search(clause))
                    valid = [i for i in range(1, 6) if (i in years) != excluded]
                    detail = ('不含' if excluded else '限') + '、'.join('大'+_YEAR[i-1] for i in years)
                    rule = {'field': 'year', 'years': valid, 'rule': detail}
                    if not year:
                        add('unknown', '请补充年级', **rule)
                    else:
                        ok = year in valid
                        add('ok' if ok else 'no', f'大{_YEAR[year-1]}年级' + ('相符' if ok else '不符'), **rule)
            limits = list(evidence_checks._sizes(clause)) if re.search(r'队|组队|人数|成员', clause) else []
            if re.search(r'\d+[-~至到—]\d+人', clause) and re.search('队|组|成员', clause):
                lo, hi = map(int, re.search(r'(\d+)[-~至到—](\d+)人', clause).groups())
                limits = [('min', lo), ('max', hi)]
            if limits:
                recognized = True
                if re.search('推荐|建议|原则上|例外|可适当|或|优先', clause):
                    add('unknown', '组队规则需确认')
                else:
                    low = max([1] + [int(n) for mode, n in limits if mode != 'max'])
                    high = min([100] + [int(n) for mode, n in limits if mode != 'min'])
                    labels = {'min': '至少', 'max': '最多', 'exact': '需'}
                    detail = '、'.join(f'{labels[mode]}{n}人' for mode, n in limits)
                    rule = {'field': 'team', 'low': low, 'high': high, 'rule': detail}
                    if low > high:
                        add('unknown', '人数限制冲突')
                    elif not team:
                        add('unknown', '请补充队伍人数', **rule)
                    else:
                        ok = low <= team <= high
                        add('ok' if ok else 'no', f'{team} 人组队' + ('相符' if ok else '不符'), **rule)
            if re.search('须|需|要求|条件|资格|仅限', clause):
                names = [_credential(n) for n in _AWARD.findall(clause)]
                if names and not re.search('无需|不要求|不需要|免于|优先|或者|或|分数|成绩|分以上|有效期', clause):
                    recognized = True
                    for name in names:
                        title = _has_award(name, awards)
                        add('ok' if title else 'unknown', f'{name} · 《{title}》' if title else f'{name}待核实')
                elif re.search('持证|证书|获奖|证明|[四六]级', clause) and not re.search('无需|不要求|不需要', clause):
                    add('unknown', '证书条件需确认')
            other = re.sub('专业不限|不限专业|无需审核|无需推荐信|无需证书', '', clause)
            if re.search(r'全日制|在校|专业|本校|学籍|学分|绩点|本科|研究生|院系|指导老?师|指导教师|20\d\d级|'
                         r'年龄|在读|推荐信|性别|男性|女性|院校|审核|通过者|学位|户籍|民族|国籍|应届|往届', other):
                add('unknown', '学籍或其他条件待核实')
            elif (not recognized and re.search('须|需|仅限|只限|限于|资格|条件|参赛对象|仅招|只招|不得|面向', other)
                  and not re.search('无需|不需要|免于|不限|不限制', other)
                  and not re.fullmatch('[一二三四五六七八九十0-9.、()]*[报名参赛申请]*[资格条件要求对象]+:?', other)):
                add('unknown', '其他条件待核实')
    if not checks:
        add('unknown', '未找到可直接核对的资格要求')
    return checks


def _when(event):
    return f'{event.day:%Y-%m-%d} {event.clock.strip()}'.strip()


def formats(group):
    """Keep presentation mode separate from a submission method or date."""
    result = {}
    for kind, choices in impact.FORMAT_EVIDENCE.items():
        facts = set()
        for doc in group:
            for clause in re.split(r'[。；;\n]', doc['quote']):
                if impact.FLEXIBLE.search(clause) and re.search('活动|比赛|竞赛|参赛|答辩', clause):
                    axis = '线上|线下' if kind == 'venue' else '工作日|周末'
                    if re.search(axis, clause):
                        facts.add('both')
                    continue
                if impact.UNCERTAIN_FORMAT.search(clause):
                    continue
                for excluded, (pattern, _) in choices.items():
                    if re.search(pattern, clause):
                        facts.update(allowed for allowed in choices if allowed != excluded)
        result[kind] = next(iter(facts)) if len(facts) == 1 else 'unknown'
    return result


def evaluate(notices, awards, websites, now, year=None, team=None):
    groups = defaultdict(list)
    for doc in notices:
        groups[updates.identity(doc)].append(doc)
    site_docs = [{'title': s['title'], 'quote': s['content'], 'id': s['url']} for s in websites]
    cards = []
    for group in groups.values():
        resolution = updates.resolve(group)
        checks = constraints(group, awards, year, team)
        times = list(dict.fromkeys(_when(e) for e in resolution.entries if e.stage == '报名'))
        conflict = bool(any(row[0].stage == '报名' for row in resolution.conflicts)
                        or len(times) > 1 or evidence_checks.date_conflict(group, site_docs))
        due = times[0] if times and not conflict else ''
        if conflict:
            checks.insert(0, {'state': 'unknown', 'label': '公告时间冲突，需核实'})
        elif not due:
            checks.append({'state': 'unknown', 'label': '报名期限待核实'})
        elif due[:10] < now.date().isoformat() or (len(due) == 16 and due <= now.strftime('%Y-%m-%d %H:%M')):
            checks.insert(0, {'state': 'no', 'label': '报名已截止'})
        elif len(due) == 10 and due == now.date().isoformat():
            checks.insert(0, {'state': 'unknown', 'label': '今天截止，时刻待核实'})
        states = {entry['state'] for entry in checks}
        status = 'no' if 'no' in states else 'unknown' if 'unknown' in states else 'ok'
        card_id = group[0]['id'] + ('#' + str(len(cards)) if group[0].get('originalTitle') else '')
        cards.append({'id': card_id, 'title': min((d['title'] for d in group), key=len),
                      'state': status, 'checks': checks, 'due': due, 'conflict': conflict,
                      'sources': [d['id'] for d in group], **formats(group)})
    return cards


def official_results(pages, topic, now):
    """A school domain does not make an old news item an open registration."""
    from urllib.parse import urldefrag

    subjects = [word for word in topic.split() if word not in (
        '学校官网', '近期竞赛', '报名', '参赛资格', '公告', '最新通知')]
    subjects = [word for word in subjects if not any(word != other and word in other for other in subjects)]
    ranked = {}
    for site in pages:
        text = site['title'] + '\n' + site['content']
        if subjects and not any(s.lower() in text.lower() for s in subjects):
            continue
        url = urldefrag(site['url']).url
        times = [e for e in updates.entries(
            {'id': url, 'title': site['title'], 'quote': site['content']}) if e.stage == '报名']
        label, score = '参考资料', 0
        if times:
            if all(e.day < now.date() or (e.day == now.date() and e.clock and
                    e.clock.strip() <= now.strftime('%H:%M')) for e in times):
                label = '已截止'
            elif len({e.value for e in times}) == 1:
                label, score = '报名线索 · 待核对', 2
            else:
                label, score = '日期待核实', 1
        elif re.search('斩获|佳绩|获奖|喜报|捷报|获.{0,9}等奖|战绩|圆满落幕|颁奖', text):
            label = '赛后消息'
        if url not in ranked or score > ranked[url][0]:
            ranked[url] = (score, {'title': site['title'], 'url': site['url'], 'content': site['content'][:420],
                                   'label': label, 'candidate': score == 2})
    return [item[1] for item in sorted(ranked.values(), key=lambda item: -item[0])[:4]]
