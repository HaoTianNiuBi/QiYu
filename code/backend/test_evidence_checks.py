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
