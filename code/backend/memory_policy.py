"""Local memory choices. Never let generated text authorize a change of state."""
import re
import unicodedata

_HYPOTHETICAL = re.compile(r'假如|假设|要是|如果|扮演|例如|比如|他说|她说|转述|引用|[「」“”"]')
_REQUEST = r'^(?:麻烦|请|帮我|你|能不能|可以|希望你|请你|现在|以后|就|直接|帮忙|给我|[，,\s]){0,8}'
_FORGET = re.compile(_REQUEST + r'(?:(?:把|将)(?P<before>.+?)(?:都|给|彻底)?'
                     r'(?:忘掉|忘了|忘记|删掉|删除|清除|移除|不再记住)(?:吧|了|好吗|可以吗)?$|'
                     r'(?:忘掉|忘记|删除|删掉|清除|移除|不要再记住|别再记住|不再记住)(?P<after>.*)$)')
_TOPIC_FILLER = re.compile(
    r'我(?:以前|现在|之前|曾经|平时|目前|刚才|刚刚)?(?:说过|说的|提到过|提过)?|'
    r'关于|对|有关|那些|那条|这条|相关|这一条|所有|全部|任何|那件事|这件事|的事|一切|那个|'
    r'记忆|记录|事情|内容|信息|偏好|喜好|习惯|最爱|(?:最|比较|特别|更|很)?喜欢|爱喝|爱吃|'
    r'什么|哪种|哪个|(?:的|是|了|吧|都|给|喝|吃|爱|在|把|先|请|还|再|要|只|想|种|个|地|不|用|吗|啊|呀|呢)|[^\w]')
_DOMAINS = {
    '茶': r'茶(?!几|色|馆|室|园|道|艺|壶|杯|叶蛋)|乌龙|普洱|龙井|铁观音',
    '饮品': r'奶茶|果汁|喝|咖啡|饮料|饮品|可乐|茶(?!几|色)',
    '饮料': r'奶茶|果汁|喝|咖啡|饮料|饮品|可乐|茶(?!几|色)',
    '学校': r'就读|毕业于|学院|大学|学校|中学',
    '专业': r'专业|主修|学的是',
    '称呼': r'叫我|称呼我|喊我|名字',
}


def normalized(text):
    return unicodedata.normalize('NFKC', text).strip().casefold()


def forget_target(text):
    """Return None for ordinary turns, empty string for an ambiguous command."""
    text = normalized(text).strip('。!?. ')
    if re.match(_REQUEST + r'(?:把|将|忘掉|忘记|删除|删掉)', text):
        text = re.sub(r'[“「"]([^“”「」"\n]+)[”」"]', r'\1', text)
    if _HYPOTHETICAL.search(text) or re.search(r'别忘|不要忘|不能忘|别删|不要删|忘了提醒|忘记提醒', text):
        return None
    first = re.split(r'[,。;！!]|以后(?:请)?不要再', text, maxsplit=1)[0].strip()
    ask = _FORGET.fullmatch(first)
    if not ask:
        return None
    target = (ask['before'] or ask['after'] or '').strip()
    # File, schedule and conversation management have separate confirmations.
    if re.search(r'文件|资料库|知识库|聊天记录|对话|日程|提醒|附件|文档|账号', target):
        return ''
    if re.fullmatch(r'(?:刚刚|刚才|上一条|上句|上一句)(?:那条|那句|说的|的|话|消息|记忆)*', target):
        return '@last'
    if re.fullmatch(r'(?:我|我的|关于我的)?(?:所有记忆|记忆库|一切|个人信息|全部|所有|我是谁)', target):
        return ''
    return target


def _subject(phrase):
    return _TOPIC_FILLER.sub('', normalized(phrase))


def _matches(topic, memory):
    content = normalized(memory['content'])
    if re.search(r'喜好|偏好|爱喝|喜欢|爱吃|口味', topic) and memory['kind'] != 'preference':
        if not re.search(r'喜欢|爱喝|爱吃|习惯|口味|偏好|最爱', content):
            return False
    key = _subject(topic)
    if key in _DOMAINS:
        return bool(re.search(_DOMAINS[key], content))
    return len(key) >= 2 and key in _subject(content)


def withdrawn(text, live, last_source=None):
    """Only user statements, never file text, model guesses or hypothetical examples."""
    target = forget_target(text)
    if target is not None:
        if target == '@last':
            return [m for m in live if m['source'] == last_source]
        return [m for m in live if target and _matches(target, m)]
    plain = normalized(text)
    if (_HYPOTHETICAL.search(plain) or '?' in plain or re.search(
            r'这次|本次|暂时|今天|今晚|替我|室友|同学说|朋友说|不想记|不要记|别记|不要保存', plain)):
        return []
    # Only retire the item explicitly negated. Liking another thing is not a revocation.
    old = re.findall(r'(?:^|[,。;!])\s*(?:我)?(?:现在|以后|已经|最近|再也|其实|以后都)?'
                     r'(?:不再喜欢|不喜欢|不再爱喝|不爱喝|不再喝|不再吃|不想再喝|不再用|不想再用)'
                     r'([^,。;!\n]{1,45}?)(?:了)?(?=[,。;!\n]|$)', plain)
    old += re.findall(r'(?:我)?(?:以前|原来|之前)(?:最)?喜欢([^,。;!]{1,36})[,。;]\s*'
                      r'(?:我)?(?:现在|以后)(?:改|只|更|最|喜欢)', plain)
    return [m for m in live if m['kind'] == 'preference' and not re.search(r'不喜欢|不爱|不再|不想', m['content'])
            and any(_subject(phrase) == _subject(m['content']) and _subject(phrase) for phrase in old)]


def forget_reply(library, count):
    if not library:
        return '这段对话没有选用记忆库。请先选择要处理的库。'
    if not count:
        return '没找到能确定的对应记忆。请说具体一点，或在记忆台账里选择。'
    return f'已停用当前库的 {count} 条相关记忆，之后不再引用。原话仍保留，彻底删除请到记忆台账确认。'


# An instruction limiting context applies to this turn, not the whole library.
_NO_PERSONAL = re.compile(
    r'(?:这(?:次|轮)|本(?:轮|次))?(?:别|不(?:要|用|需(?:要)?|必|可|准|允许|想让你)|无需|禁止|不|请勿|勿)'
    r'(?:再|去|调用|动用|用|使用|结合|根据|访问|调取|参考|读取|提及|引用|查看|查阅|查|看|依赖|带上|考虑|附带|提取|检索|发送|上传){0,4}'
    r'(?:任何|以前的|之前的|过去的|全部|我(?:的)?|个人|本地|已有|已保存的|历史|当前|这份|这个|之前|长期|以往|保存的|旧|聊天|对话|相关|关于我的|知识库中的|上传的|用户){0,5}'
    r'(?:记忆|资料|知识库|记录|上下文|历史|聊天|对话|偏好|个人信息|个人数据|个人背景|个人情况|个人经历|画像|档案|过往信息)|'
    r'(?:别|禁止|请勿|不要|不必|不用|无需|不要再)(?:再)?(?:用|使用|参考|提及|查看|查|结合|根据|调取|调用|带上)'
    r'(?:我的|个人|关于我|与我有关的|以前的|之前的|历史|过往|保存的|所有|任何){1,4}(?:信息|数据|背景|经历|情况|消息)|'
    r'(?:忽略|不带入|跳过|排除)(?:我的|之前的|所有|已有|历史|以往|个人|长期|原来|此前的|过去的|之前|过去|全部|聊天){0,5}(?:记忆|资料|记录|历史|信息|偏好|上下文|对话)|'
    r'(?:只|仅)(?:用|根据|看|按|基于|回答)(?:当前|这次|本次|本轮|这条|这句|本条)(?:的)?(?:输入|问题|消息|内容|提问|话)|'
    r'不带(?:上)?(?:我的)?(?:个人|任何)?(?:信息|记忆|资料)|当作(?:我们)?第一次(?:见面|聊天)')
_MATH = re.compile(r'[0-9〇零一二两三四五六七八九十百千]+(?:\.\d+)?(?:[)%]*)'
                   r'(?:加上?|减去?|乘以?|除以?|[+×÷*/x−-])[(]*[0-9〇零一二两三四五六七八九十百千]')
_STANDALONE = re.compile(r'^(?:请|请问|麻烦|帮我|能不能|你知道|解释一下|介绍一下|告诉我|简单说说){0,4}'
                         r'(?:什么是|什么叫|如何评价|如何看待|怎么评价|翻译[这一下成]|把下[面列]|科普一下|解释下|写一个|编写一个|'
                         r'(?:python|javascript|java|c\+\+|css|html|sql|react|vue|typescript).{0,20}(?:怎么|如何|是什么)|'
                         r'.{1,14}(?:的首都|的英文|的拼音|的面积|的含义|的定义|的公式|的区别|的原理)(?:是|有|叫|为))')
_PERSONAL_CUE = re.compile(r'我的|根据我|结合我|对我|给我推荐|适合我|我(?:之前|以前|刚才|上传|提过|说过|收藏|保存|在|有|喜欢)|'
                           r'参赛|证书|知识库|资料|记忆|之前|前面|刚才|偏好|用上|接着|上文|上面|如前|继续|那(?:个|份|张|次)')


def declines_context(text):
    return bool(_NO_PERSONAL.search(re.sub(r'\s+', '', normalized(text))))


def omit_personal(text):
    plain = re.sub(r'\s+', '', normalized(text))
    if _NO_PERSONAL.search(plain):
        return True
    # Keep numerical questions about someone's own schedule, certificate or plans in scope.
    if _MATH.search(plain) and not re.search(r'我(?:的|有|买|要|准备|想|在|之前|剩|上|下)|'
                                           r'日程|会议|课程|比赛|参赛|资料|通知|截止|提醒|报名|队伍|目标|证书|预算|学分|时间表|分钟|小时|年级|奖项', plain):
        return True
    return bool(_STANDALONE.search(plain) and not _PERSONAL_CUE.search(plain))


_STATEMENT = re.compile(
    r'^(?:我(?:是|的目标|的计划|计划|准备|打算|决定|想在|喜欢|不喜欢|更喜欢|希望|经常|习惯|通常|偏好|讨厌|'
    r'负责|学的是|读|在|就读|们队|们组|目前是|现在是|今年读)|本人是|今年我要)')
_SEEKING_INFORMATION = re.compile(
    r'[?？]|帮|给我|查|找|请|想知道|推荐|建议|介绍|参考|根据|结合|适合|报名|资格|条件|'
    r'怎么|什么|如何|可以|能否|吗|何时|几点|多久|几号|哪|多少|截止|核对|提醒|对照|通知|公告|文件|证书|'
    r'告诉我|需要|该带|要带|总结|整理|提取|解释|读一读|看看|分析|为什么|有没有|能不能|是不是')


def self_report(text):
    """Route a plain statement without starting either extraction or document retrieval."""
    return bool(_STATEMENT.match(text.strip()) and not _SEEKING_INFORMATION.search(text))


def routine(text):
    """Only an explicit first-person habit. No questions, third-party accounts or one-offs."""
    return bool(re.match(r'^我(?:通常|经常|平常|平时|一般都|每天|每周|总是|习惯|喜欢|偏好|不喜欢).{2,}', text)
                and not re.search(r'[?？]|吗|呢|哪|多少|怎么|如何|什么|几[点次天]|能不能|是不是|要不要|为什么|'
                                  r'昨天|今天|今晚|这次|偶尔|临时|最近一次|想知道|你觉得|请帮|告诉我|难道|假[如设]', text))


def recall_only(text):
    """A recall question is not a reassertion. Retain genuine facts after a question."""
    parts = [p.strip() for p in re.split(r'[。!?;，,\n]', normalized(text)) if p.strip()]
    return bool(parts and re.match(r'^(?:请问|那|所以)?你(?:还|现在还|现在|是否还|是否)?(?:记得|记住了|知道|记不记得)', parts[0])
                and re.search(r'哪|什么|几|怎么|多少|谁|吗$|呢$|么$', parts[0])
                and all(re.match(r'^(?:只[说答写用回]|一句话|请简短|不记得就|不知道就|不确定就|别猜|不要猜|如实说)', p)
                        for p in parts[1:]))


_EPHEMERAL = re.compile(
    r'^(?:我)?(?:今天|今晚|刚才|这次|本次|此刻|这回|临时|这会儿|明天|现在)(?:就|才|暂时|还)?'
    r'(?:只(?:有|能|剩|想|要|用)|仅有|有点|很累|不太想|有空|好累|想休息|算了|没时间|没有时间)|'
    r'^(?:请)?(?:帮我|给我|麻烦你|你能|能不能|只说|只回答|用一句话|不要展开|今天先|这次先|就想做一件)|'
    r'^(?:今天|今晚|明天|周[一二三四五六日天])(?:去|参加|只有|上午去|下午去|晚上去)')


def temporary(text):
    """One-off instructions are valid for the reply, not personal facts."""
    return bool(_EPHEMERAL.search(normalized(text)))
