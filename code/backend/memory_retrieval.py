"""Rank eligible memories without reading from another scope or calling a provider."""

import re
import unicodedata

import memory_policy


_WORD = re.compile(r'[a-z0-9]+|[\u3400-\u9fff]+')
_FILLER = re.compile(
    r'你还记得|你记得|记得吗|帮我|告诉我|请问|我想知道|我的|我以前|我之前|'
    r'我(?:平时|最|比较|特别|一般|更|也|每次)?(?:喜欢|习惯|不喜欢|很爱|偏好|经常|打算|决定|想要|希望|计划)|'
    r'我现在|我今天|我觉得|你觉得|一下|什么|哪些|哪个|哪所|怎么样|怎么|如何|吗|呢'
)

_PROFILE_QUERY = re.compile(
    r'自我介绍|个人简介|个人陈述|简历|履历|面试介绍|了解我多少|对我了解多少|'
    r'介绍一下我|介绍我自己|(?:我有|我的|关于我).{0,8}(?:经历|特长|技能|背景)|我是谁'
)
_SCHOOL_QUERY = re.compile(
    r'(?:我|本人).{0,12}(?:哪[个所家]|什么|哪儿|哪里).{0,6}(?:学校|大学|学院|院校|上学|就读|读书|毕业|读的)|'
    r'(?:我|本人).{0,8}(?:就读|上学|读书|毕业).{0,6}(?:哪[个所家儿里]?|什么|啥)|'
    r'我的(?:学校|院校)|(?:我|本人).{0,8}(?:学校|院校).{0,6}(?:叫啥|叫什么|哪[个所家]|名字|名称)'
)
_EDUCATION_QUERY = re.compile(r'(?:我|本人).{0,8}(?:哪[个级]|什么|啥|几).{0,5}(?:专业|年级)|我的(?:专业|年级|教育背景)')
_AWARD_QUERY = re.compile(
    r'(?:我的|我有|根据我).{0,12}(?:证书|获奖|奖项|比赛成绩)|'
    r'我.{0,8}(?:得过|获过|拿过|拿到过|获得过|取得过).{0,8}(?:奖|证书|名次)|'
    r'我.{0,8}(?:哪[些个]|什么|啥).{0,5}(?:奖|证书|名次)|我的(?:奖学金|荣誉)'
)
_RECOMMENDATION = re.compile(r'推荐|挑选|帮我选|适合我|我能|我可以|我想|值得|有(?:哪些|什么|啥).{0,10}(?:可以|能|适合)')
_OPPORTUNITY = re.compile(r'竞赛|比赛|赛事|参赛|报名|项目|活动|机会|招募')

_SCHOOL_FACT = re.compile(
    r'就读(?:于|在)|毕业于|我的(?:学校|院校)(?:是|叫)|'
    r'我(?:在|是|现在是|目前是).{1,35}(?:大学|学院|中学|职校|学校|中专|高职).{0,12}(?:学生|在读|上学|读书|读大[一二三四五]|毕业|的|$)'
)
_EDUCATION_FACT = re.compile(
    r'(?:我在.{1,45}(?:大学|学院|学校)读大[一二三四五]|学的是.{2,25})|'
    r'(?:我在读|我是|我读|我现在是|我目前是).{0,8}(?:大[一二三四五]|研[一二三]|本科|硕士|博士|高中|初中)|'
    r'我的专业|我(?:学的|主修|就读).{0,8}(?:专业|工程|科学|技术)|在读(?:本科|硕士|博士|研究生)|'
    r'我(?:今年|现在)?读(?:大[一二三四五]|研[一二三]|本科|硕士|博士|高中|初中)'
)
_AWARD_FACT = re.compile(
    r'(?:获得|拿到|拿了|获评|获颁|荣获|通过|考过|考取|取得|获).{0,24}(?:奖|证书|称号|名次|省[一二三]|前\d)|'
    r'获奖|一等奖|二等奖|三等奖|优秀奖|金奖|银奖|铜奖|获奖证书|资格证书'
)
_EXPERIENCE = re.compile(
    r'我.{0,10}(?:负责|担任|主导|参与|完成|开发|做过|做了|写过|实习|学过|掌握|擅长|熟悉|会用|会写)|'
    r'我.{0,5}(?:专业|技能|经历)|项目分工|团队成员|志愿服务|课程设计'
)
_PARTICIPATION = re.compile(r'线上|线下|现场|远程|周末|工作日|周[一二三四五六日天]|异地|出省|出市|过夜')
_PARTICIPATION_CONDITION = re.compile(
    r'只能|只看|只考虑|只(?:能)?参加|只报名|仅(?:限|能|看|考虑|参加)|偏好|更喜欢|接受|都可以|都能|'
    r'不(?:能|想|再只|限|去)|有空|没空|上课|课表|时间冲突|方便|需要|得去'
)


_BROAD_RECALL = re.compile(
    r'^(?:请|你|还|告诉我|说说|关于我|你都|你还|现在){0,4}(?:记得|知道|记住了|记下了|记住)'
    r'(?:关于我|我的|我|些什么|些|什么|哪些|多少|事情|信息|内容|事|吗|了|呢|都){0,7}[?。!]*$')
_GENERAL_PREFERENCE = re.compile(r'(?:你记得|我的|有什么|了解我).{0,6}(?:哪些偏好|什么偏好|偏好|爱好|喜好|习惯)(?:是什么|是啥|吗|有哪些|呢)?[?。!]*$')
# No zero-score padding. Broad recall is explicit, otherwise even the newest item needs a reason.
_TOPIC_PAIRS = [(re.compile(q), re.compile(f)) for q, f in (
    (r'喝|饮料|饮品|买杯|奶茶|口味|茶[？?吗呢]|咖啡', r'喝|饮料|饮品|咖啡|果汁|乌龙|茶(?!几|壶|馆)|普洱'),
    (r'上学|去学校|怎么去|怎么到|通勤|交通', r'通勤|(?:地铁|公交|骑车|步行|骑行|骑单车|开车|坐车|走路).{0,9}(?:学校|上学|上班|去)|'
     r'(?:我一般|我通常|我习惯|我平时|我每天|我经常|上学|上班|学校).{0,9}(?:地铁|公交|骑车|步行|骑行|骑单车|开车|坐车|走路)'),
    (r'看.{0,7}(?:小说|书籍|[类种些]书|什么书)|读.{0,7}(?:小说|书籍|[类种些]书|什么书)|阅读偏好|喜欢.{0,7}小说',
     r'看.{0,8}(?:小说|书籍|书)|读.{0,8}(?:小说|书籍|书)|喜欢.{0,9}小说|阅读偏好'),
    (r'心情|失落|难过|答辩没|安慰|委屈|情绪|倾诉|压力|难受|沮丧', r'心情|倾听|听我|建议|安慰|情绪|安静|低落|压力|共情'),
    (r'画画|绘画|画笔|图鉴|绘图', r'写生|画画|绘画|铅笔|水彩|彩铅|画笔|图鉴|素描|速写|手绘'),
    (r'写生', r'写生|铅笔|水彩|彩铅|画笔|素描|速写'),
    (r'备考|英语|听力|四级|六级|学英语', r'备考|英语|英文|听力|四级|六级|学英语|刷题|真题'),
    (r'报名|能不能报|可以报|组队|队友|比赛|竞赛|资格|参赛', r'队长|队伍|我们队|组队|参赛|大[一二三四五]|年级'),
    (r'猫.{0,6}叫|宠物|猫咪|狗狗', r'猫叫|狗叫|猫咪|宠物|狗狗'),
    (r'怎么称呼|我叫什么|我的名字', r'叫我|我叫|名字|称呼|昵称'),
    (r'集合|几点到|多久到|提前到|赴约|出发|迟到|出门前', r'提前|到场|迟到|准时|早到'),
    (r'社团|活动|写生', r'社长|负责人|记录员|社团|活动|后勤'),
    (r'我的分工|我负责|我的职责', r'社长|负责人|记录员|社团|担任|我的分工|我负责'),
)]


_GOAL_ASK = re.compile(r'长期目标|我的目标|什么目标|我(?:以前|之前|曾经)?的计划|之前.{0,10}(?:打算|想做|想在|准备)|'
                       r'目标.{0,6}(?:什么|进度|哪|下一步|怎么)|(?:这个月|今年|本学期|这学期).{0,6}(?:计划|目标)|'
                       r'想完成什么|继续.{0,6}(?:目标|计划)|为.{0,5}目标')
_NEXT_STEP = re.compile(r'做点什么|做什么|干点什么|干什么|做哪一件|做一件|挑一件|安排点什么|做个小事|从哪里开始|'
                        r'学点什么|学一会|下一步|要紧的事|今天的重点|推进一点|一点小事|帮我挑件|值得做的事')
_LONG_HORIZON = re.compile(r'长期|这学期|本学期|学年|明年|今年|毕业|考研|备考|坚持|每周|每天|完成一本|年底')
_COMMUNICATION = re.compile(r'回答|回复|给我建议|先说|先给|先听|结论|解释|安慰')
_ACTIVITY = [re.compile(s) for s in (
    r'图鉴|绘画|画画|手绘|画.{0,5}(?:叶|画|花|风景)|写生|素描|彩铅|插画',
    r'英语|英文|四级|六级|听力|雅思|单词|口语|外语',
    r'健身|运动|训练|跑步|锻炼|马拉松',
    r'编程|写代码|程序设计|前端|后端|python|javascript|算法',
    r'读书|看书|阅读|读.{0,5}页',
)]


def important_first(rows, limit):
    """Reserve a portion of a limited overview for current, longer-term goals."""
    if len(rows) <= limit:
        return rows
    goals = [m for m in rows if m['kind'] == 'goal']
    goals.sort(key=lambda m: not _LONG_HORIZON.search(m['content']))
    reserved = goals[:max(1, limit // 3)]
    return sorted(rows, key=lambda m: m not in reserved)[:limit]


def _goal_context(query, memories):
    if not (_GOAL_ASK.search(query) or _NEXT_STEP.search(query)):
        return []
    if re.search(r'别.{0,3}(?:学习|任务|计划)|不想.{0,4}(?:学习|工作|计划)|只想休息', query):
        return []
    goals = [m for m in memories if m['kind'] == 'goal']
    if '长期' in query:
        # A goal explicitly scoped to this week should not displace a longer plan.
        sustained = [m for m in goals if _LONG_HORIZON.search(m['content'])
                     and not re.search('这周|本周|这几天|这两天|今天|明天', m['content'])]
        goals = sustained or goals
    terms = _terms(_FILLER.sub(' ', query))
    goals.sort(key=lambda m: (_overlap(terms, m['content']),
                              bool(_LONG_HORIZON.search(m['content']))), reverse=True)
    return goals[:3]


def _normalize(text):
    return unicodedata.normalize('NFKC', text).casefold()


def _terms(text):
    terms = set()
    for group in _WORD.findall(text):
        if group.isascii():
            if len(group) > 1:
                terms.add(group)
        else:
            terms.update(group[index:index + width]
                         for width in (2, 3) for index in range(len(group) - width + 1))
    return terms


def _overlap(query_terms, content):
    shared = query_terms & _terms(content)
    strong = sum(term.isascii() or len(term) == 3 for term in shared)
    weak = len(shared) - strong
    return 2 * min(strong, 4) + min(weak, 4) if strong or weak >= 2 else 0


def select_memories(query, memories, *, limit=12):
    """Select active, authorized rows supplied in newest-first order by the caller."""
    if limit <= 0 or memory_policy.omit_personal(query):
        return []
    query = _normalize(query)
    broad = _BROAD_RECALL.fullmatch(query)
    preference = _GENERAL_PREFERENCE.search(query)
    topics = [facts for match, facts in _TOPIC_PAIRS if match.search(query)]
    search_text = _FILLER.sub(' ', query)
    if _NEXT_STEP.search(query) or _GOAL_ASK.search(query):
        # A time budget is a constraint on the answer, not a shared topic.
        search_text = re.sub(r'(?:仅有|只有|只剩|就剩|还有|只用|只有不到)[零一二两三四五六七八九十百半\d]+个?(?:分钟|小时|分)', ' ', search_text)
    query_terms = _terms(search_text)
    profile = _PROFILE_QUERY.search(query)
    school = _SCHOOL_QUERY.search(query)
    education = _EDUCATION_QUERY.search(query)
    award = _AWARD_QUERY.search(query)
    recommendation = _RECOMMENDATION.search(query) and _OPPORTUNITY.search(query)
    goals = _goal_context(query, memories)
    linked_topics = [obj for obj in _ACTIVITY if any(obj.search(g['content']) for g in goals)]
    ranked = []
    for memory in memories:
        # The saved clause is the current value, including any user correction.
        content = _normalize(memory['content'])
        kind = memory['kind']
        score = _overlap(query_terms, content)
        if memory in goals:
            score += 17 if _LONG_HORIZON.search(content) else 12
        elif goals and kind == 'preference' and any(topic.search(content) for topic in linked_topics):
            score += 9
        if kind == 'preference' and _COMMUNICATION.search(content) and (
                goals or re.search('怎么建议|给我建议|怎么回答|怎么回复|提建议', query)):
            score += 5
        if broad or (preference and kind == 'preference'):
            score += 2
        if any(pattern.search(content) for pattern in topics):
            score += 7
        if kind == 'fact':
            if (profile or school) and _SCHOOL_FACT.search(content):
                score += 14 if school else 8
            if (profile or education) and _EDUCATION_FACT.search(content):
                score += 14 if education else 8
            if (profile or award) and _AWARD_FACT.search(content):
                score += 14 if award else 8
            if profile and _EXPERIENCE.search(content):
                score += 8
        if recommendation:
            if _PARTICIPATION.search(content) and _PARTICIPATION_CONDITION.search(content):
                score += 16
            elif _OPPORTUNITY.search(content):
                score += 5
            if kind == 'fact' and (_SCHOOL_FACT.search(content) or _EDUCATION_FACT.search(content) or _EXPERIENCE.search(content)):
                score += 5
        if score > 0:
            ranked.append((score, memory))
    # Recency breaks ties only among relevant items.
    ranked.sort(key=lambda item: item[0], reverse=True)
    relevant = [memory for _, memory in ranked]
    return important_first(relevant, limit) if broad else relevant[:limit]
