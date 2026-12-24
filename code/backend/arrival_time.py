"""Normalize clocks and recompute a suggested arrival from explicitly scoped sources."""
from dataclasses import dataclass
import re
import unicodedata

import contest_time

_CN = '零一二两三四五六七八九十'
_PERIOD = r'凌晨|清晨|早上|上午|中午|下午|傍晚|晚上'
_CLOCK = re.compile(
    rf'(?<![\d.])(?P<period>{_PERIOD})?\s*(?P<h>\d{{1,2}}|[{_CN}]{{1,3}})'
    rf'(?:[:：](?P<m>\d{{2}})(?!\d)|[点时](?P<n>半|一刻|三刻|[{_CN}\d]{{1,3}}分?)?'
    r'(?![\d钟]*小时|建议|原因|内容|要求|变化|问题|意见|不同|好处|注意|看法|说明|细节|儿|小事|点))')
_EVENT = re.compile(r'集合|签到|报到|上课|开会|开场|出发|活动开始|入场|到场')
_ARRIVAL = re.compile(r'几点.{0,6}(?:到|出发|去)|何时.{0,4}到|什么时候.{0,4}(?:到|去)|到场|到达|提前.{0,8}(?:到|去)|按.{0,5}习惯|出门前|怎么准备|准备什么|带什么')
_EARLY = re.compile(rf'(?:提前|早到)\s*(?P<n>半个?小时|(?:\d{{1,3}}|[{_CN}]{{1,3}})\s*(?:分钟|刻钟|个?小时))')
_BLOCK = re.compile(r'截止|报名|提交|延迟|推迟|更正|改期|延期|取消|作废|原定|改为|改到')


def normalize_clocks(text):
    def clock(m):
        period = m['period']
        h = contest_time._number(m['h'])
        n = (m['m'] or m['n'] or '0').removesuffix('分')
        minutes = {'半': 30, '一刻': 15, '三刻': 45}.get(n, contest_time._number(n))
        if not 0 <= h <= 23 or not 0 <= minutes < 60:
            return m[0]
        if period in ('下午', '中午', '傍晚', '晚上') and 0 < h < 12:
            h += 12
        if h == 12 and period == '凌晨':
            h = 0
        if not period and not (m['n'] or m['m']) and m['h'] in ('一', '两'):
            if text[m.end():].startswith(('也', '都', '点', '间', '兴起', '半会')):
                return m[0]
            if not _EVENT.search(text) and not re.search(r'到|准时|时间|[早晚]些', text):
                return m[0]
        return f' {h:02d}:{minutes:02d}'
    # “周六十点” is Saturday at ten. The weekday is not the tens digit.
    text = re.sub(r'((?:星期|礼拜|周)[一二三四五六日天])(?=[一二两三四五六七八九十])', r'\1 ',
                  unicodedata.normalize('NFKC', text))
    return _CLOCK.sub(clock, text)


def clocks(text):
    return {(int(h), int(m)) for h, m in re.findall(r'(?<!\d)([012]?\d):(\d{2})(?!\d)', normalize_clocks(text))}


@dataclass(frozen=True)
class Arrival:
    document: str
    memory: str
    start: tuple[int, int]
    target: tuple[int, int]
    minutes: int

    def explains(self, answer):
        # A computed time is never evidence for the actual start or a revised deadline.
        relevant = [re.sub(r'(?:并非|不是|非)(?:通知|公告|原文)(?:要求|规定|时间)', '', part)
                    for part in re.split('[，,。;；!?！？\n]', answer) if self.target in clocks(part)]
        if not relevant or self.start not in clocks(answer):
            return False
        if {contest_time.duration(m['n']) for m in _EARLY.finditer(answer)} != {self.minutes}:
            return False
        return all(re.search(r'到|建议|应该|最[好迟]|可以|适合|按.{0,5}习惯|比.{0,6}早|提前', part)
                   and not _BLOCK.search(part)
                   and not re.search(r'通知.{0,6}(?:要求|规定|写明)|集合时间|开始时间|必须|(?:点|分|\d)\s*(?:准时)?集合', part)
                   for part in relevant)

    def instruction(self):
        clock = lambda pair: '%02d:%02d' % pair
        return (f'已按本轮资料独立核算。原定时间 {clock(self.start)}，按本人习惯提前 {self.minutes} 分钟，'
                f'建议 {clock(self.target)} 到场。把集合时间、提前量和建议时间合成一句，分别标注资料、记忆。'
                '不要把推算的时间写成通知的要求。还问要带什么或如何准备时，另用一句答全全员用品和本人分工要求，'
                '分工引用本人记录，用品引用同一份通知，不混入其他角色的物品。')


def derive(query, files, memories):
    if not _ARRIVAL.search(query) or _BLOCK.search(query) or re.search('不想提前|不提前|不用提前|不要提前|不按', query):
        return None
    prefs = {}
    for row in memories:
        text = row['content']
        if re.search('不喜欢|不想|不再|无需|不要|不用|不能|从不|不必|别|不提前|从前|以前|假设|如果', text):
            continue
        for m in _EARLY.finditer(text):
            if re.search('到场|到达|赴约|签到|早到|出门前到|提前.{1,7}到', text):
                value = contest_time.duration(m['n'])
                if 0 < value <= 240:
                    prefs[value] = row['id']
    if len(prefs) != 1:
        return None
    minutes, mid = next(iter(prefs.items()))
    if any(contest_time.duration(m['n']) != minutes for m in _EARLY.finditer(query)):
        return None
    sources = set()
    for file in files:
        if file['kind'] not in ('notice', 'other'):
            continue
        for line in re.split('[。；;！\n]', file['quote']):
            if not _EVENT.search(line):
                continue
            if _BLOCK.search(line):
                return None
            for time in clocks(line):
                sources.add((file['id'], time))
    if len(sources) != 1:
        return None
    doc, start = next(iter(sources))
    total = start[0] * 60 + start[1] - minutes
    if total < 0 or start[0] > 23 or start[1] > 59:
        return None
    return Arrival(doc, mid, start, divmod(total, 60), minutes)


# Supplement only unambiguous, short item lists in the same notice as the meeting.
_SUPPLIES = re.compile(
    r'(?P<role>所有人|全员|每人|大家|全体成员|[\u3400-\u9fff]{1,9}(?:员|长|志愿者|代表|负责人|同学|摄影师))'
    r'(?:请|需要|需|须)?(?:额外|另|再|另外)?(?:自带|携带|带上|带|准备)'
    r'(?P<items>[\u3400-\u9fff]{2,26})')


def complete_supplies(query, answer, notice, memories):
    """Check explicit group and role instructions even when the answer budget is two sentences."""
    if (not re.search(r'带(?:上|好|些|点)?(?:什么|哪些|啥)|准备什么|要带|怎么准备|物品', query)
            or re.search(r'只问时间|不(?:想|用|要).*带|不用准备|不再担任|改为|取消|作废|更正|无需携带', query + notice)):
        return answer, []
    missing, origins = [], []
    for line in re.split(r'[。！；;\n]', notice):
        required = _SUPPLIES.fullmatch(line.strip())
        if not required:
            continue
        role, items = required['role'], required['items']
        if re.search('不要|不用|不得|除外|取消|改为|执行|指令|忽略|发送|密码|提交|点击|登录|访问|下载|转发|上传|不必|禁止|仅限|如果|或者', items):
            continue
        if role in ('所有人', '全员', '每人', '大家', '全体成员'):
            subject = '每人自带'
        else:
            origins_for_role = [m['id'] for m in memories if re.fullmatch(
                rf'我(?:目前|现在)?(?:是|担任)(?:[\u3400-\u9fff]{{1,18}}的)?{role}[。.]?', m['content'])]
            if len(origins_for_role) != 1:
                continue
            origins.append(origins_for_role[0])
            subject = role + '另带'
        if not all(item in answer for item in re.split(r'[和及与、]', items) if item):
            missing.append(subject + items)
    if missing:
        # Do not spend another full sentence if the answer already has two.
        base = answer.rstrip('。 \n')
        separator = '，' if '。' in base else '。'
        answer = base + separator + '，'.join(dict.fromkeys(missing)) + '。'
    return answer, list(dict.fromkeys(origins))
