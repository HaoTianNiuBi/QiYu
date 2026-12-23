"""Parse explicit constraints on a preview, independently of any notice deadline."""
from datetime import date, timedelta
import re
import unicodedata

_NUMBER = r'(?:\d+(?:\.\d+)?|[零一二两三四五六七八九十]+)'
_DURATION = re.compile(
    rf'(?P<h>{_NUMBER})个?(?P<extra>半)?小时(?:半|(?P<m>{_NUMBER})分(?:钟)?)?'
    rf'|半个?小时|(?P<mins>{_NUMBER})分钟|(?P<quarters>{_NUMBER})刻钟')
_DAY = re.compile(r'(?:(\d{4})[年./-])?(\d{1,2})月(\d{1,2})[日号]?|(?<!\d)(\d{4})[./-](\d{1,2})[./-](\d{1,2})(?!\d)')
_WEEK = re.compile(r'(下下|下|这|本)?(?:周|星期|礼拜)([一二三四五六日天末])')
_RELATIVE = {'今天': 0, '今早': 0, '今晚': 0, '明天': 1, '明早': 1, '明晚': 1, '大后天': 3, '后天': 2}


def _number(text):
    if text.isdecimal():
        return int(text) if len(text) <= 4 else -1
    text = text.replace('两', '二')
    digits = '零一二三四五六七八九'
    if re.fullmatch('[一二三四五六七八九]?十[一二三四五六七八九]?', text):
        tens, ones = text.split('十')
        return (digits.index(tens) if tens else 1) * 10 + (digits.index(ones) if ones else 0)
    return digits.index(text) if len(text) == 1 and text in digits else -1


def _compact(text):
    return ''.join(unicodedata.normalize('NFKC', text).split())


def duration(text):
    matches = list(_DURATION.finditer(_compact(text)))
    if not matches:
        return 60
    if len(matches) != 1:
        return 0
    m = matches[0]
    if m['h']:
        integer, _, decimal = m['h'].partition('.')
        h, minutes = _number(integer), _number(m['m'] or '0')
        half = m['extra'] or m[0].endswith('半')
        if h < 0 or not 0 <= minutes < 60 or (half and (decimal or minutes)):
            return 0
        if decimal:
            if len(decimal) > 2 or int(decimal) * 60 % (10 ** len(decimal)) or minutes:
                return 0
            minutes = int(decimal) * 60 // (10 ** len(decimal))
        return h * 60 + minutes + (30 if half else 0)
    if m['mins'] or m['quarters']:
        return max(0, _number(m['mins'] or m['quarters'])) * (15 if m['quarters'] else 1)
    return 30


def dates(text, today):
    """Only relative days or full dates. No silent roll-over into next year."""
    text = _compact(text)
    days = set()
    for m in _DAY.finditer(text):
        parts = m.group(1, 2, 3) if m[2] else m.group(4, 5, 6)
        if not parts[0]:
            raise ValueError('请补全年份，或指定今天、明天等日期。')
        try:
            target = date(*map(int, parts))
        except ValueError:
            raise ValueError('请核对安排日期。') from None
        days.add((target, target))
    for word in re.findall('|'.join(_RELATIVE), text):
        target = today + timedelta(days=_RELATIVE[word])
        days.add((target, target))
    for m in _WEEK.finditer(text):
        if re.search(r'(只|仅)(看|考虑|参加)$', text[:m.start()]):
            continue
        name = m[2].replace('天', '日').replace('末', '六')
        offset = '一二三四五六日'.index(name) - today.weekday()
        if m[1]:
            offset += {'下下': 14, '下': 7, '这': 0, '本': 0}[m[1]]
        elif offset < 0 and not (m[2] == '末' and offset == -1):
            offset += 7
        target = today + timedelta(days=offset)
        days.add((target, target + timedelta(days=int(m[2] == '末'))))
    if not days:
        return today, today + timedelta(days=6)
    if len(days) > 1:
        raise ValueError('请先指定一个安排日期。')
    first, last = days.pop()
    if last < today or (last - today).days > 366:
        raise ValueError('请指定今天起一年内的日期。')
    return max(today, first), last


_CLOCK = re.compile(r'(?<!\d)(\d{1,2}|[一二两三四五六七八九十]{1,3})(?:点(半|\d{1,2}分)?|:(\d{2}))')


def hours(text, minutes):
    """Return a requested Beijing-time window. Never ignore a written clock."""
    text = _compact(text)
    early = bool(re.search('上午|早上|明早|今早|清晨', text))
    afternoon = '下午' in text
    evening = bool(re.search('晚上|今晚|明晚|傍晚', text))
    start, end = (480, 720) if early else (720, 1080) if afternoon else (1080, 1320) if evening else (480, 1320)
    clocks = list(_CLOCK.finditer(text))

    def value(match):
        hours = _number(match[1])
        mins = 30 if match[2] == '半' else int((match[2] or match[3] or '0').rstrip('分'))
        if not 0 <= hours < 24 or not 0 <= mins < 60:
            raise ValueError('请核对可用时段。')
        dayparts = re.findall('上午|早上|明早|今早|清晨|中午|下午|晚上|今晚|明晚|傍晚', text[:match.start()])
        if dayparts and dayparts[-1] in ('中午', '下午', '晚上', '今晚', '明晚', '傍晚') and 0 < hours < 12:
            hours += 12
        return hours * 60 + mins

    if len(clocks) == 1:
        m = clocks[0]
        moment = value(m)
        if re.match('以?前|之前|为止', text[m.end():]):
            end = moment
        elif re.match('以?后|之后|起', text[m.end():]):
            start = moment
        else:
            start, end = moment, moment + minutes
    elif len(clocks) == 2 and re.search(r'到|至|[-~—–]', text[clocks[0].end():clocks[1].start()]):
        start, end = map(value, clocks)
    elif clocks or sum([early, afternoon, evening]) > 1:
        raise ValueError('请指定一个连续时段。')
    if end > 1439 or start >= end:
        raise ValueError('请指定当天有效的起止时间。')
    return f'{start // 60:02}:{start % 60:02}', f'{end // 60:02}:{end % 60:02}'
