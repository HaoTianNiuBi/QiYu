"""Local date matching shared by agenda actions and source previews."""
from datetime import datetime, timedelta, timezone
import re

import knowledge


_PHASE = re.compile(r'(初赛|复赛|决赛|校赛|省赛|国赛|全国赛|校内|全国)(?=(?:参赛)?(?:报名|提交|作品|材料|上传))')


def changed_lines(after, current_text):
    """Never infer a deadline from an ellipsized line in the preview."""
    if not after:
        return []
    current = set(current_text.splitlines())
    return [line for line in after if line in current and knowledge.DEADLINE_DATE.search(knowledge.normalize_ocr(line))]


def _entries(quote):
    text = knowledge.expand_date_range(knowledge.normalize_ocr(quote))
    text = re.sub(r'((?:截止|截至)(?:日期|时间)?[：:]?)\s*\n\s*', r'\1', text)
    for line in text.splitlines():
        for clause in knowledge._deadline_clauses(knowledge.normalize_deadline_changes(line)):
            if re.search(r'取消|作废|已过期', clause):
                continue
            if re.search(r'原定|原(?:报名|提交|作品)?截止', clause) and not knowledge.DEADLINE_REVISION.search(clause):
                continue
            dates = list(knowledge.DEADLINE_DATE.finditer(clause))
            if not dates or any(m[5] and not m[6] and re.search('[:：]', m[0]) for m in dates):
                continue
            # Validate even Feb 29 without assuming a calendar year for the user.
            yearless = all(not match[1] for match in dates)
            if yearless:
                pos = dates[0].start()
                clause = clause[:pos] + '2000年' + clause[pos:]
            phase = _PHASE.search(clause)
            for stage, day, clock in knowledge._deadline_entries(clause):
                yield stage, phase[0] if phase else '', day, yearless, clock.strip()


def options(title, quotes, now):
    results = []
    for quote in quotes:
        for stage, phase, day, yearless, clock in _entries(quote):
            label = '截止日期' if stage == '截止' else stage + '截止'
            action = phase + stage
            name = title if stage == '截止' or title.endswith(action) else f'{action} · {title}'
            item = {'title': name[:100], 'label': label, 'quote': quote}
            if phase:
                item['phase'] = phase
            if yearless:
                item['monthDay'] = f'{day.month}月{day.day}日'
                if clock and clock != '24:00':
                    item['time'] = clock
            else:
                if day < now.date():
                    continue
                item['dueDay'] = day.isoformat()
                if clock:
                    hours, minutes = map(int, clock.split(':'))
                    deadline = datetime.fromordinal(day.toordinal()) + timedelta(hours=hours, minutes=minutes)
                    if deadline <= now:
                        continue
                    item['deadline'] = deadline.isoformat(timespec='minutes')
            if item not in results:
                results.append(item)
    return results


def can_schedule(quotes):
    now = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
    return any(options('', [quote], now) for quote in quotes)
