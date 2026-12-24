"""Check concrete, high-consequence claims against the cited material.

This is a conservative field verifier, not an entailment model. When a claim
cannot be supported it returns original excerpts rather than a second guess.
"""
import re
import unicodedata

import arrival_time
import attachment_layout
import knowledge
import notice_updates

_YEAR = re.compile(r'大[一二三四五]|[一二三四五]年级|[12]\d{3}级')
_SIZE = re.compile(r'(?:每队|每组|队伍|组队|队员|成员|人数|限|至多|最多|至少|不超过|不多于|上限|下限|可以带|可以有|可携带|组建|允许带)'
                   r'[^。；，\d]{0,10}?([一二三四五六七八九十两\d]{1,3})\s*(?:个)?(?:人|名|位)')
_RANK = re.compile(r'(?:(?:国家|省|市|校|院)级)?(?:特等|[一二三]等|优秀|金|银|铜)奖')
_SIGN = re.compile(r'不可|不能|不得|不符合|不允许|不含|不接受|禁止|不包括|无法|不具备|不招|不满足|排除')
_ELIGIBLE = re.compile(r'(?:你|我|该同学|用户)[^不未无没。！？]{0,8}(?:可以(?:报名|参加|参赛)|可直接参加|可报名|符合.{0,6}(?:条件|资格|要求)|具备参赛资格|满足.{0,4}要求)')
_RELEVANT = re.compile(r'资格|年级|允许|仅限|报名|截止|提交|每队|人数|组队|队伍|人[。；]|奖|参加|要求|限于')
_TIME = re.compile(r'(?<!\d)([012]?\d)[:：](\d{2})(?!\d)')
_NUM = dict(zip('一二三四五六七八九十两', [*range(1, 11), 2]))
_SPLIT = re.compile(r'[。！!？?\n；;]+')
_RULES = re.compile(r'年级|参赛资格|组队|人数|报名资格|几个人|每队|队伍|报名要求|队员|参赛要求|可以参赛|可以报名')


def _norm(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text))


def _sizes(line):
    for m in _SIZE.finditer(line):
        label = m[0]
        count = str(_NUM.get(m[1], m[1]))
        qualifier = 'min' if re.search('至少|不少于|下限|起码', label) else 'max' if re.search(
            '最多|上限|不超过|至多|限|不得超过|不多于', label) else 'exact'
        yield qualifier, count


def _claims(text):
    for raw in _SPLIT.split(text):
        line = _norm(raw)
        if not line:
            continue
        for short in re.split('[，,]', line):
            for yr in _YEAR.findall(short):
                yield ('年级', yr.replace('年级', '').removeprefix('大'), bool(_SIGN.search(short)))
            for limit, n in _sizes(short):
                yield ('人数', n, limit)
            for rank in _RANK.findall(short):
                yield ('奖项', rank, bool(_SIGN.search(short)))
        # Match dates and clocks as a single fact. A time on a different row
        # never supports this date, even when both are registration events.
        for clause in knowledge._deadline_clauses(arrival_time.normalize_clocks(raw)):
            stage = knowledge._deadline_stage(clause) or ''
            for d in knowledge.DEADLINE_DATE.finditer(clause):
                day = (int(d[2]), int(d[3]))
                label = '月日'
                if d[1]:
                    day = (int(d[1]), *day)
                    label = '日期'
                yield (label, day, stage)
                if d[5]:
                    clock = int(d[5])
                    if d[4] in ('中午', '下午', '晚上') and 1 <= clock < 12:
                        clock += 12
                    minutes = 30 if d[6] == '半' else int(d[6] or 0)
                    yield (label + '时刻', (*day, clock, minutes), stage)
                    yield ('时刻', (clock, minutes), stage)
            for h, m in _TIME.findall(clause):
                yield ('时刻', (int(h), int(m)), stage)


def _supported(claim, facts):
    field, value, qualifier = claim
    for f, val, q in facts:
        if (field, f) in (('月日', '日期'), ('月日时刻', '日期时刻')):
            f, val = field, val[1:]
        if field == '奖项' and f == field and val.endswith(value) and q == qualifier:
            return True
        if (field, value) != (f, val):
            continue
        if field in ('日期', '时刻', '月日', '日期时刻', '月日时刻') and (not qualifier or not q or qualifier == q):
            return True
        if q == qualifier:
            return True
    return False


def reference_lines(query, sources, max_lines=4):
    lines = []
    for item in sources:
        candidates = []
        for line in item['quote'].splitlines():
            if not line.strip() or not _RELEVANT.search(line) or len(line) > 240:
                continue
            score = len(knowledge._words(line) & knowledge._words(query))
            if _RULES.search(query) and (_YEAR.search(line) or _SIZE.search(line)):
                score += 7
            candidates.append((score, line.strip()))
        for _, line in sorted(candidates, key=lambda x: -x[0])[:3]:
            if len(lines) >= max_lines:
                break
            lines.append(f'《{item["title"]}》「{line}」')
    return lines


def _personal_grade(text, query, memories):
    """A self-introduction may state a year confirmed by a single, unambiguous personal source."""
    if not knowledge.RESUME_QUERY.search(query) or re.search('仅限|限于|限制|允许|报名|必须|资格|要求', text):
        return None, None
    claims = {claim for claim in _claims(text) if claim[0] == '年级' and not claim[2]}
    if len(claims) != 1:
        return None, None
    claim = claims.pop()
    expected = _NUM.get(claim[1])
    explicit = stated_profile(query)[0]
    if explicit:
        return (claim, None) if expected == explicit else (None, None)
    rows = [(m, stated_profile(m['content'])[0]) for m in memories]
    if not expected or {year for _, year in rows if year} != {expected}:
        return None, None
    return claim, next(m for m, year in rows if year == expected)


def annotated_errors(raw, files, memories=(), query=''):
    """Resolve memory and document markers together, retaining file-specific checks."""
    if not files or '[资料:' not in raw:
        return []
    by_id = {s['id']: s['quote'] for s in files}
    failures = set()
    offset = 0
    advice = arrival_time.derive(query, files, memories)
    text = re.sub(r'\[(?:记忆|资料|网页|胶囊):[^\]\n]*\]', '', raw)
    computed = advice and advice.explains(text)
    # Keep the memory labels intact until the associated clauses have been checked.
    for marker in re.finditer(r'(?:\[资料:[^\]\n]+\][ \t]*)+', raw):
        section = raw[offset:marker.start()]
        offset = marker.end()
        if '[网页:' in section:
            continue  # Web references are checked against their cited texts in verify().
        section = re.sub(r'\[(?:记忆|胶囊):[^\]\n]*\]', '', section)
        ids = re.findall(r'\[资料:([^\]\n]+)\]', marker[0])
        section_facts = set(_claims('\n'.join(by_id[i] for i in ids if i in by_id)))
        if computed and advice.document in ids:
            section_facts.add(('时刻', advice.target, ''))
        # A personal year can never authorize an unrelated award, cap or deadline.
        grade, _ = _personal_grade(section, query, memories)
        if grade:
            section_facts.add(grade)
        failures.update(c[0] for c in _claims(section) if not _supported(c, section_facts))
    return sorted(failures)


def _link_sources(result, query, files, memories):
    """Only attach evidence we can match locally. Unrelated uncited facts still fail."""
    text = result['text']
    mids = list(result.get('citations', ()))
    docs = list(result.get('knowledgeSources', ()))
    grade, origin = _personal_grade(text, query, memories)
    matched = [origin] if origin else []
    if knowledge.RESUME_QUERY.search(query):
        majors = {}
        for memory in memories:
            major = re.fullmatch(r'(?:我(?:的)?)?(?:主修|专业(?:是|为)|学的是|所学专业是)([^，。！？,;；\n]{2,32})[。.]?',
                                 memory['content'].strip())
            if major:
                majors[major[1].removesuffix('专业')] = memory
        if len(majors) == 1:
            name, source = next(iter(majors.items()))
            if len(name) >= 2 and name in text:
                matched.append(source)
    for m in matched:
        if m['id'] not in mids:
            mids.append(m['id'])
    advice = arrival_time.derive(query, files, memories)
    suggestion = advice and advice.explains(text)
    if suggestion:
        notice = next(s['quote'] for s in files if s['id'] == advice.document)
        result['text'], roles = arrival_time.complete_supplies(query, text, notice, memories)
        for mid in (advice.memory, *roles):
            if mid not in mids:
                mids.append(mid)
        if not any(s['id'] == advice.document for s in docs):
            docs.extend(s for s in files if s['id'] == advice.document)
    # Do not infer a source from shared wording. Require an exact project/prize pair.
    if not docs:
        linked = [file for file in files if file.get('kind') == 'award' and any(
            name in text and rank in text for name, rank, _ in attachment_layout.certificates(file['quote']))]
        if len(linked) == 1:
            docs.extend(linked)
    if docs:
        result['knowledgeSources'] = docs
    if mids:
        result['citations'] = mids
    return grade, advice if suggestion else None


def _mismatched_award(text, files, cited):
    """Checking ranks alone would let two projects in one file exchange prizes."""
    projects = {}
    for source in files:
        if source['id'] in cited and source.get('kind') == 'award':
            for project, rank, _ in attachment_layout.certificates(source['quote']):
                projects.setdefault(project, set()).add(rank)
    if not projects:
        return False
    labels = re.compile('|'.join(re.escape(name) for name in sorted(projects, key=len, reverse=True)))
    for sentence in _SPLIT.split(text):
        names, ranks = labels.findall(sentence), _RANK.findall(sentence)
        if not names or not ranks:
            continue
        # Covers “甲（一等奖）和乙（二等奖）” as well as “甲、乙分别获一等奖、二等奖”.
        if len(names) == len(ranks):
            pairs = zip(names, ranks)
        else:
            pairs = ((name, rank) for part in re.split('[，,、]', sentence)
                     for name in labels.findall(part) for rank in _RANK.findall(part))
        if any(not any(actual.endswith(rank) for actual in projects[name]) for name, rank in pairs):
            return True
    return False


def _standing(claims, notices, cited):
    """A literal match in an old notice may no longer be true."""
    dates = [c for c in claims if c[0] in ('日期', '月日', '日期时刻', '月日时刻')]
    if not dates or len(notices) < 2:
        return set()
    resolution = notice_updates.resolve(notices)

    def matches(e):
        if e.doc not in cited:
            return False
        stamp = (e.day.year, e.day.month, e.day.day)
        minutes = tuple(map(int, e.clock.strip().split(':'))) if e.clock else ()
        for field, value, stage in dates:
            if stage and stage != e.stage:
                continue
            actual = stamp[1:] if field.startswith('月日') else stamp
            if field.endswith('时刻'):
                actual += minutes
            if actual == value:
                return True
        return False

    errors = set()
    for group in resolution.conflicts:
        if any(matches(e) for e in group):
            errors.add('公告日期冲突')
    for latest, replaced in resolution.replaced.items():
        if any(matches(e) for e in replaced) and not matches(latest):
            errors.add('公告已更正')
    return errors


def stated_profile(*excerpts):
    """Use unambiguous personal statements only, never hypothetical or quoted rules."""
    personal = [line for excerpt in excerpts for line in re.split('[,。;!?、\n]', _norm(excerpt))
                if not re.search('如果|假如|假设|要是|原来|以前|去年|明年|并非|不是|还没|曾经', line)]
    years = {m[1] for line in personal if (m := re.fullmatch(
        r'(?:本人|我|用户)(?:现在|目前|今年)?(?:的年级是|是|在|就读于?|在读|读)?'
        r'(?:[^。，,!?]{1,35}(?:大学|学院|学校)(?:在读|读|上|的)?)?大([一二三四五])(?:的?学生|年级)?', line))}
    sizes = {m[1] for line in personal if (m := re.fullmatch(
        r'(?:我们(?:的)?(?:队伍|队|小组|团队|组)?|我队|我的队伍|队伍)(?:现在|目前)?'
        r'(?:一共|共有?|有|总共)?(?:有)?([1-9]\d?|100|[一二两三四五六七八九十])个?人(?:组队)?', line))}
    year = _NUM[next(iter(years))] if len(years) == 1 else None
    teams = {int(n) if n.isdecimal() else _NUM[n] for n in sizes}
    return year, next(iter(teams)) if len(teams) == 1 else None


def _eligibility(query, cited, memories, files):
    """For personal eligibility, evaluate notice rules, not the number of citations."""
    import contest_review
    notices = [s for s in files if s['kind'] == 'notice' and s['id'] in cited]
    awards = [s for s in files if s['kind'] == 'award' and s['id'] in cited]
    if not notices:
        return {'资格'}
    year, team = stated_profile(query, *memories)
    checks = contest_review.constraints(notices, awards, year, team)
    issues = {'个人条件' for rule in checks if rule['state'] != 'ok'}
    if notice_updates.resolve(notices).conflicts:
        issues.add('公告冲突')
    return issues


def verify(result, query, files, pages=(), memories=()):
    """Use only prompt-authorized sources. Drop unsupported text before persistence."""
    grade, arrival = _link_sources(result, query, files, memories)
    cited = {s['id'] for s in result.get('knowledgeSources', ())}
    cite_web = {s['url'] for s in result.get('webSources', ())} if result.get('webSourcesCited') else set()
    cited_text = [s['quote'] for s in files if s['id'] in cited]
    cited_text.extend(s['content'] for s in pages if s['url'] in cite_web)
    cited_text.extend(m['content'] for m in memories if m['id'] in result.get('citations', ()))
    text = result['text']
    claims = set(_claims(text))
    facts = set(_claims('\n'.join(cited_text)))
    if knowledge.RESUME_QUERY.search(query):
        # A certificate may describe an award category, not the student's current year.
        facts = {c for c in facts if c[0] != '年级'}
        if grade:
            facts.add(grade)
    if arrival:
        facts.add(('时刻', arrival.target, ''))
    unsupported = {c[0] for c in claims if not _supported(c, facts)}
    unsupported.update(result.pop('_claim_errors', ()))
    if _mismatched_award(text, files, cited):
        unsupported.add('奖项归属')
    notices = [s for s in files if s['kind'] == 'notice']
    unsupported.update(_standing(claims, notices, cited))
    if _ELIGIBLE.search(text):
        personal = [m['content'] for m in memories if m['id'] in result.get('citations', ())]
        unsupported.update(_eligibility(query, cited, personal, files))
    if not unsupported:
        return result
    originals = reference_lines(query, files)
    detail = '、'.join(sorted(unsupported))
    message = f'{detail}与引用依据不一致或缺少出处，暂不下结论。'
    if originals:
        message += '\n' + '\n'.join(originals)
    result.update(text=message, knowledgeSources=files, provider='local-knowledge', citations=[])
    if pages:
        result['webSources'] = [{k: p[k] for k in ('number', 'title', 'url')} for p in pages]
        result['webSourcesCited'] = False
    return result


def date_conflict(files, sites):
    for local in files:
        for web in sites:
            a, b = notice_updates.identity(local), notice_updates.identity(web)
            if a[0] != b[0] or (a[1] and b[1] and a[1] != b[1]):
                continue
            left = list(notice_updates.entries(local))
            right = list(notice_updates.entries(web))
            if any(x.stage == y.stage and x.phase == y.phase and x.value != y.value for x in left for y in right):
                return True
    return False
