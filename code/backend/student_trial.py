"""Two matched fictional tasks. No workspace, identity, answer logging or paid calls."""
from functools import lru_cache
import sqlite3

import evidence_checks
import knowledge
import notice_updates

CASES = {
    'bamboo': ('青篁杯创意竞赛', [
        ('青篁杯创意竞赛通知', '请各班组织报名。每队最多3人，指导教师不计入人数。'
         '报名截止时间为2027年4月8日17:00。\n作品提交截止时间为2027年4月18日20:00。请交源代码和演示视频。'),
        ('白露杯短片竞赛通知', '每队最多5人。报名截止时间为2027年4月10日17:00，作品提交截止时间为2027年4月22日20:00。'),
        ('青篁杯创意竞赛更正公告', '因机房检修，报名截止时间改为2027年4月12日17:00。作品提交时间与参赛条件不变。'),
    ]),
    'creek': ('溪桥杯设计竞赛', [
        ('溪桥杯设计竞赛通知', '请各院组织参赛。每队最多4人，指导教师不计入人数。'
         '报名截止时间为2027年5月9日17:00。\n作品提交截止时间为2027年5月19日20:00。请交设计稿和演示视频。'),
        ('远山杯海报竞赛通知', '每队最多2人。报名截止时间为2027年5月11日17:00，作品提交截止时间为2027年5月23日20:00。'),
        ('溪桥杯设计竞赛更正公告', '因场地调整，报名截止时间改为2027年5月13日17:00。作品提交时间与参赛条件不变。'),
    ]),
}


def prepare(case):
    """Use normal ingestion, retrieval and reconciliation on an ephemeral DB."""
    event, documents = CASES[case]
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    try:
        c.executescript(knowledge.SCHEMA)
        for index, (title, note) in enumerate(documents):
            filename, data = title+'.txt', note.encode('utf8')
            parsed = knowledge.parse_file(filename, data)
            knowledge.save_file(c, 'trial', case, str(index), filename, title, 'notice', data, parsed, index+1)
        question = event + '报名和作品提交分别什么时候截止？'
        matches = knowledge.evidence(c, 'trial', case, question, lambda _: True)
        selected = knowledge._deadline_sources(question, matches)
    finally:
        c.close()

    timeline = notice_updates.resolve(selected)
    hints = []
    for stage in ('报名', '作品提交'):
        entries = [e for e in timeline.entries if e.stage == stage]
        values = {e.value for e in entries}
        if len(values) == 1 and not any(e[0].stage == stage for e in timeline.conflicts):
            entry = entries[0]
            hints.append({'label': stage + '截止', 'value': f'{entry.day.month}月{entry.day.day}日{entry.clock}',
                          'document': int(entry.doc), 'revised': entry in timeline.replaced})
    sizes = [(int(doc['id']), size) for doc in selected for tag, size in evidence_checks._sizes(doc['quote'])
             if tag == 'max']
    if len({v for _, v in sizes}) == 1:
        hints.append({'label': '队员上限', 'value': sizes[0][1]+'人', 'document': sizes[0][0], 'revised': False})
    return {'case': case, 'event': event, 'hints': hints,
            'documents': [{'title': t, 'note': n} for t,n in documents]}


@lru_cache(maxsize=1)
def samples():
    return [prepare(case) for case in CASES]
