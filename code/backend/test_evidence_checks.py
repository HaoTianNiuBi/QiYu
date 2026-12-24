"""Regression probes for source grounding, corrections and permissions."""
from datetime import date, datetime

import pytest

import daily_brief
import evidence_checks as check
import knowledge
import main
from test_memory import client, send
from test_knowledge_workspace import upload
from test_agenda_drafts import drafts, selected

ORIGINAL = '星澜杯编程竞赛'
BODY = '报名截止：2027年2月8日17:00。\n作品提交截止：2027年2月18日17:00。'
ASK = ORIGINAL + '报名什么时候截止？'


@pytest.mark.parametrize('claim', [
    '大一新生可以参加，每队限6人。', '不允许大二参加。', '每队至少3人。',
    '报名截止2027年3月8日16:00。', '作品提交截止2027年3月7日16:00。',
    '获得国家级一等奖。', '报名截止到3月7日19:00。'])
def test_verified_claims_reject_wrong_dimensions(client, monkeypatch, claim):
    doc = upload(client, '星帆杯设计竞赛', '仅允许大二学生报名。\n每队限3人。\n报名截止：2027年3月7日16:00。\n校级一等奖')
    monkeypatch.setattr(main.deepseek, 'completion', lambda *a, **kw: (claim + '[资料:' + doc['id'] + ']', 'fixture'))
    response, _ = send(client, '星帆杯设计竞赛的年级要求和组队人数上限各是什么？')
    result = response.json()
    assert '暂不下结论' in result['text']
    assert result['knowledgeSources'][0]['id'] == doc['id']
    assert '_claim_errors' not in result


@pytest.mark.parametrize('citation', ('', '[资料:unknown]'))
def test_uncited_specific_claim(client, monkeypatch, citation):
    upload(client, '星帆杯设计竞赛', '每队限3人。')
    monkeypatch.setattr(main.deepseek, 'completion', lambda *a, **kw: ('每队限6人。' + citation, 'fixture'))
    result = send(client, '星帆杯设计竞赛的组队人数上限是多少？')[0].json()
    assert '6人' not in result['text'] and '3人' in result['text']


def test_per_sentence_evidence_is_not_interchangeable():
    files = [{'id': 'a', 'quote': '每队限3人。'}, {'id': 'b', 'quote': '每队限6人。'}]
    assert check.annotated_errors('每队限3人。[资料:a]每队限6人。[资料:b]', files) == []
    assert check.annotated_errors('每队限6人。[资料:a]每队限3人。[资料:b]', files) == ['人数']


@pytest.mark.parametrize('suffix,note', [
    ('延期公告', '报名截止时间从2027年2月8日17:00调整为2027年2月12日17:00。'),
    ('更正公告', '报名截止时间更正为2027年2月12日17:00。'),
    ('补充通知', '报名截止时间调整为2027年2月12日17:00。')])
def test_newer_bulletin_wins_even_if_uploaded_first(client, suffix, note):
    update = upload(client, ORIGINAL+suffix, note)
    src = selected(client, BODY, title=ORIGINAL)
    info = send(client, ASK)[0].json()
    assert '02月12日' in info['text'] and '02月08日' not in info['text']
    assert {d['id'] for d in info['knowledgeSources']} == {src['id'], update['id']}
    assert '02月18日' in send(client, ORIGINAL+'最晚哪天交作品？')[0].json()['text']
    with main.db() as c:
        who = c.execute('SELECT owner FROM knowledge_files LIMIT 1').fetchone()[0]
        updates = [entry['dueDay'] for _, entry in daily_brief._deadlines(
            c, who, 'life', datetime(2027, 2, 1), lambda _: True)]
    assert sorted(updates) == ['2027-02-12', '2027-02-18']
    assert [i['dueDay'] for i in drafts(client, src)] == ['2027-02-18']


def test_unresolved_disagreement_and_other_library(client):
    src = selected(client, BODY, title=ORIGINAL)
    upload(client, ORIGINAL + '补充通知', '报名截止：2027年2月25日。', bid='study')
    assert '冲突' not in send(client, ASK)[0].json()['text']
    upload(client, ORIGINAL + '补充通知', '报名截止：2027年2月25日。')
    result = send(client, ASK)[0].json()
    assert '冲突' in result['text'] and '待核实' in result['text']
    assert [d['dueDay'] for d in drafts(client, src)] == ['2027-02-18']


@pytest.mark.parametrize('q', ('报名和作品提交分别什么时候截止？', '最晚哪天交作品？', '的报名和交件各是哪一天？'))
def test_more_phrasings(q):
    notice = dict(title=ORIGINAL, filename=ORIGINAL+'.txt', id='a', kind='notice', quote=BODY)
    result = knowledge.deadline_answer(ORIGINAL+q, [notice], date(2027, 2, 1))
    assert result and '02月18日' in result['text']
    assert ('02月08日' in result['text']) == ('报名' in q)


@pytest.mark.parametrize('claim,invalid', [('2027年2月8日17:00。', True), ('2月8日17:00。', True),
    ('报名截止2027-02-08 12:00，作品提交截止2027年2月15日17:00。', False),
    ('作品提交截止2027年2月8日12:00。', True), ('2月15日17:00。', False), ('你可以带4个人一起参加。', True)])
def test_dates_and_times_remain_paired_across_stages(claim, invalid):
    files = [dict(id='a', kind='notice', title='甲杯', quote='报名截止2027年2月8日12:00，作品提交截止2027年2月15日17:00。每队限2人。')]
    response = check.verify({'text': claim, 'knowledgeSources': files}, '请核对', files)
    assert ('暂不下结论' in response['text']) is invalid


def test_different_editions_not_flagged_as_conflict():
    local = [dict(id='x', title='第八届竹叶杯', quote='报名截止2027年3月2日。')]
    other = [dict(id='y', title='第七届竹叶杯', quote='报名截止2026年3月12日。')]
    assert not check.date_conflict(local, other)


def test_unqualified_award_does_not_establish_personal_grade():
    docs = [dict(id='a', kind='notice', title=ORIGINAL, quote='仅限大二。'),
            dict(id='b', kind='award', title='获奖证书', quote='摄影一等奖')]
    for q in ('我能报吗？', '我是大一，能报吗？', '如果我是大二呢？', '我不是大二。能参加吗？'):
        answer = check.verify({'text': '你符合参赛条件。', 'knowledgeSources': docs}, q, docs)
        assert '暂不下结论' in answer['text']
    evidence = [dict(content='我现在是大二。', id='m')]
    answer = check.verify({'text': '你符合参赛条件。', 'knowledgeSources': docs, 'citations': ['m']},
                          '能报名吗？', docs, memories=evidence)
    assert answer['text'] == '你符合参赛条件。'


def test_an_old_citation_cannot_support_a_superseded_deadline():
    docs = [dict(id='a', kind='notice', title=ORIGINAL, quote=BODY),
            dict(id='b', kind='notice', title=ORIGINAL + '更正公告', quote='报名截止改为2027年2月12日17:00。')]
    old = check.verify({'text': '报名截止2月8日。', 'knowledgeSources': docs[:1]}, ASK, docs)
    assert '暂不下结论' in old['text'] and '2月12日' in old['text']
    for text in ['报名截止2月12日17:00。', '作品提交截止2027年2月18日17:00。']:
        assert check.verify({'text': text, 'knowledgeSources': docs}, ASK, docs)['text'] == text
    docs[1].update(title=ORIGINAL + '补充通知', quote='报名截止2027年2月12日。')
    conflict = check.verify({'text': '报名截止2月12日。', 'knowledgeSources': docs}, ASK, docs)
    assert '冲突' in conflict['text']


OUTING = '周六去写生，按我的习惯我应该几点到、带什么？'
INVITE = {'kind': 'notice', 'id': 'n', 'title': '写生', 'quote': '周六上午九点在青竹楼集合。自带铅笔。'}
PREF = {'id': 'pref', 'content': '我喜欢提前十分钟到场。'}


def grounded(text, query=OUTING, files=(INVITE,), memories=(PREF,)):
    draft = {'text': text, 'citations': [], 'knowledgeSources': list(files), 'provider': 'model'}
    return check.verify(draft, query, files, memories=memories)


@pytest.mark.parametrize('target', ['8:50', '08：50', '八点五十分', '上午8点50分'])
def test_time_suggestion_must_be_a_reproducible_inference(target):
    text = f'通知原定 09:00 集合，按你习惯提前十分钟，建议{target}到场。'
    result = grounded(text)
    assert result['text'] == text and result['citations'] == ['pref']
    assert not check.annotated_errors(text + '[资料:n]', [INVITE], [PREF], OUTING)


@pytest.mark.parametrize('answer', [
    '9:00集合，你提前十分钟，建议八点五十一分到达。', '九点集合，提前10分钟，建议8:51到场。',
    '9:00集合，提前5分钟，建议8:50到场。', '通知规定08:50到场，九点集合，提前十分钟。',
    '约定09:00，提前10分钟，08:50是报名截止时间。', '建议提前十分钟，8:50到达。',
])
def test_wrong_times_or_a_suggestion_presented_as_a_fact_are_blocked(answer):
    assert '暂不下结论' in grounded(answer)['text']


@pytest.mark.parametrize('query,answer', [
    (OUTING, '周六上午09:00在青竹楼集合，按你提前十分钟的习惯，建议08:50到达（这是推算，不是通知要求）。'),
    ('周末社团出去画画，我出门前该准备什么？', '周六上午九点在青竹楼集合，习惯提前十分钟到，可以按八点五十分到集合点来安排。')
])
def test_explaining_the_time_calculation_is_allowed(query, answer):
    assert grounded(answer, query)['text'] == answer


def test_time_needs_authorized_unambiguous_sources():
    text = '九点集合，按习惯提前十分钟，建议八点五十到场。'
    other = {**PREF, 'id': 'different', 'content': '我喜欢提前十五分钟到场'}
    alternative = dict(INVITE, id='second', quote='周六十点集合。')
    for prefs in ([], [other], [other, PREF], [dict(PREF, content='我不喜欢提前十分钟到场。')]):
        assert '暂不下结论' in grounded(text, memories=prefs)['text']
    assert '暂不下结论' in grounded(text, files=[INVITE, alternative])['text']


def test_awards_keep_their_own_page_and_personal_year(client):
    certificates = '\n'.join(f'【第 {i} 页】\n附件{i}\n荣誉证书\n【图 1 · 证书】\n项目名称：{name}\n'
                              f'奖项等级：{rank}\n颁发单位：春山组委会'
                              for i, name, rank in [(1, '青竹计划', '省级二等奖'), (2, '银杏课程', '校级一等奖')])
    upload(client, '双页获奖证书', certificates, kind='award')
    q = '按我的年级和证书写两句自我介绍。'
    with main.db() as c:
        owner = c.execute('SELECT owner FROM knowledge_files').fetchone()[0]
        doc, = knowledge.evidence(c, owner, 'life', q, lambda _: True)
    assert all(part in doc['quote'] for part in ['第 1 页', '第 2 页', '【图 1 · 证书】', '青竹计划', '省级二等奖', '银杏课程', '校级一等奖'])
    student = {'id':'m', 'content':'我在绵阳城市学院读大二'}
    answer = '我是大二学生。青竹计划获省级二等奖，银杏课程获校级一等奖。'
    assert not check.annotated_errors('我是大二学生[记忆:m]。' + answer.split('。')[1] +
                                      '[资料:' + doc['id'] + ']', [doc], [student], q)
    bio = grounded('我是数字媒体技术专业学生。青竹计划获得省级二等奖。', q, [doc],
                   [student, {'id': 'major', 'content': '学的是数字媒体技术'}])
    assert bio['citations'] == ['major']
    verified = grounded(answer, q, [doc], [student])
    assert verified['citations'] == ['m'] and verified['text'] == answer
    paired = '我的获奖项目有青竹计划（获春山组委会颁发的省级二等奖）和银杏课程（获东林学院颁发的校级一等奖）。'
    assert grounded(paired, q, [doc], [student])['text'] == paired
    for bad in [answer.replace('大二','大一'), '青竹计划获校级一等奖，银杏课程获省级二等奖。',
                '报名要求大二。青竹计划获省级二等奖。', '青竹计划获国家级二等奖。', '大二学生，每队限3人。']:
        assert '暂不下结论' in grounded(bad, q, [doc], [student])['text']
    assert '暂不下结论' in grounded(answer, q, [doc], [student, {'id':'x', 'content':'我是大三学生'}])['text']


def test_intro_uses_todays_direct_statement_before_old_records_or_award_group():
    doc = {'kind': 'award', 'id': 'a', 'title': '青竹证书', 'quote': '大二组，青竹计划省级二等奖。'}
    earlier = {'id': 'm', 'content': '我是大二学生'}
    query = '我现在读大三，帮我结合证书写一段自我介绍。'
    answer = '我是大三学生。青竹计划获省级二等奖。'
    assert grounded(answer, query, [doc], [earlier])['text'] == answer
    assert not check.annotated_errors(answer + '[资料:a]', [doc], [earlier], query)
    wrong = answer.replace('大三', '大二')
    assert '暂不下结论' in grounded(wrong, query, [doc], [earlier])['text']
    assert '暂不下结论' in grounded(wrong, '参考证书写自我介绍。', [doc], [])['text']


def test_two_part_answer_must_not_drop_the_requested_items_or_assign_someone_elses():
    notice = dict(INVITE, quote=('周六上午九点在青竹楼集合。\n所有人自带速写本和铅笔。\n'
                                '活动记录员请额外携带绿色签到册。\n后勤同学请带折叠推车。'))
    role = {'id': 'role', 'content': '我是拾叶社的活动记录员'}
    first = '通知定于周六上午9:00在青竹楼集合。按你提前10分钟到场的习惯，建议8:50到达。'
    answer = grounded(first, files=[notice], memories=[PREF, role])
    assert set(answer['citations']) == {'pref', 'role'}
    assert all(x in answer['text'] for x in ('速写本', '铅笔', '绿色签到册'))
    assert '折叠推车' not in answer['text'] and answer['text'].count('。') == 2
    assert grounded(answer['text'], files=[notice], memories=[PREF, role])['text'] == answer['text']
    for content in ['室友是活动记录员', '我不是活动记录员', '我以前是活动记录员']:
        partial = grounded(first, files=[notice], memories=[PREF, dict(role, content=content)])
        assert '速写本' in partial['text'] and '签到册' not in partial['text'] and 'role' not in partial['citations']
    time_only = grounded(first, '周六几点到？', files=[notice], memories=[PREF, role])
    assert time_only['text'] == first and time_only['citations'] == ['pref']
