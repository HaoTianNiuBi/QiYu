import base64
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import knowledge
import knowledge_compare as compare
import main
from test_attachment_coverage import sample
from test_knowledge_workspace import upload
from test_memory import client


PATH = '/api/knowledge/life/compare'


def selection(*files, **params):
    return {'files': [{'id': item['id'], 'version': item['version']} for item in files], **params}


def run(client, *files, **params):
    res = client.post(PATH, json=selection(*files, **params))
    res.raise_for_status()
    assert 'no-store' in res.headers['cache-control']
    return res.json()


def test_local_order_and_versioned_original_offsets(client, monkeypatch):
    monkeypatch.setattr(main.deepseek, 'completion', lambda *_: pytest.fail('local mode contacted provider'))
    text = ('🍃 青原大学\r\n【第 1 页】\r\n报名截止：\r\n2027 年 2 月 3 日 18:00。\r\n'
            '参赛对象：在校本科生。每队 2 至 3 人。\r\n【第 2 页】\n'
            '作品提交截止：2027年3月8日。提交材料：项目介绍和演示视频。')
    first = upload(client, '春晖杯', text)
    second = upload(client, '白露杯', '报名截止 2027-04-03，作品提交截止 2027-04-30。')
    before = client.get('/api/data/state').json()
    result = run(client, second, first, fields=[])
    assert not result['usedModel']
    assert result['sources'] == [{'id': item['id'], 'title': item['title'], 'version': 1} for item in (second, first)]
    rows = {row['field']: row['cells'] for row in result['rows']}
    assert list(rows) == list(compare.DEFAULT_FIELDS)
    assert '04-03' in rows['报名截止'][0]['quote'] and '04-30' not in rows['报名截止'][0]['quote']
    assert '04-30' in rows['提交截止'][0]['quote']
    assert rows['组队要求'][0] == {'text': '未找到依据', 'quote': '', 'offset': -1, 'page': None}
    for key, word, page in [('报名截止', '18:00', 1), ('提交截止', '3月8日', 2), ('参赛资格', '本科生', 1),
                            ('组队要求', '3 人', 1), ('提交材料', '演示视频', 2)]:
        cell = rows[key][1]
        assert cell['page'] == page and word in cell['text']
        actual = text.encode('utf-16-le')[cell['offset'] * 2:].decode('utf-16-le')
        assert actual.startswith(cell['quote']) and cell['quote']
    assert before == client.get('/api/data/state').json()


def test_custom_and_tail_matching(client):
    a = upload(client, '设备甲', '开头' + '甲' * 58000 + '供电电压：3.3V。')
    b = upload(client, '设备乙', '乙' * 235 + '供电电压：5V。📎 支持 C++。')
    result = run(client, a, b, fields=[' 供电电压 ', 'c++'])
    voltage, lang = result['rows']
    assert voltage['field'] == '供电电压'
    assert '3.3V' in voltage['cells'][0]['quote'] and voltage['cells'][0]['offset'] > 57000
    assert '5V' in voltage['cells'][1]['quote']
    assert not lang['cells'][0]['quote'] and 'C++' in lang['cells'][1]['quote']


def test_pdf_scan_mixed_page_and_unchanged_ocr_quote(client, monkeypatch):
    legacy = '报 名 截 止 ： 2 0 2 7 年 4 月 2 2 日 1 6 ： 0 0 。'
    scans = iter(['参赛资格：本科生。', legacy])
    monkeypatch.setattr(knowledge, '_image', lambda *_: next(scans))
    upload_pdf = client.post('/api/knowledge/life/files', json={
        'filename': '初赛.pdf', 'kind': 'notice', 'content': base64.b64encode(sample('image', 'mixed')).decode(),
    })
    upload_pdf.raise_for_status()
    other = upload(client, '冬雪杯', '报名截止：待定。')
    deadline, eligibility = run(client, upload_pdf.json(), other, fields=['报名截止', '参赛资格'])['rows']
    assert deadline['cells'][0]['quote'] == legacy and deadline['cells'][0]['page'] == 2
    assert eligibility['cells'][0]['text'] == '本科生。' and eligibility['cells'][0]['page'] == 1


def test_distinguish_dates_revisions_and_private_list_items(client):
    a = upload(client, '甲', '报名开始于2027-03-05。报名费于4月1日截止缴纳。提交材料截止：2027-04-30。')
    b = upload(client, '乙', '报名截止2027-01-12。更正：报名截止改为2027-01-20。\n'
                          '请于2027年2月10日18:00前提交项目书。\n提交材料：\n1.作品计划书\n2.视频\n'
                          '3.证明' + '甲' * 420 + '学 号 1234\n组队要求：每队 2 人。')
    rows = {row['field']: row['cells'] for row in run(client, a, b)['rows']}
    assert not rows['报名截止'][0]['quote'] and '01-20' in rows['报名截止'][1]['quote']
    assert '04-30' in rows['提交截止'][0]['quote'] and '18:00' in rows['提交截止'][1]['quote']
    assert not rows['提交材料'][0]['quote']
    assert rows['提交材料'][1]['quote'] == '提交材料：\n1.作品计划书\n2.视频'
    assert rows['组队要求'][1]['text'] == '每队 2 人。'


def test_deadlines_respect_stage_and_ignore_start_date_changes(client):
    notices = [
        '报名开始时间改为2027年3月3日。报名截止时间为2027年3月10日。\n作品提交截止：2027年3月20日。',
        '请于2027年3月10日前完成报名并提交报名表。作品上传截止：2027年3月20日。',
        '报名时间：2027年3月1日至3月10日。报名成功后，请于3月25日前上传作品。',
        '报名开始时间调整为2027年3月3日。作品上传入口开放时间改为2027年3月10日。',
    ]
    files = [upload(client, f'通知{i}', text) for i, text in enumerate(notices)]
    registration, work = run(client, *files, fields=['报名截止', '作品提交截止'])['rows']
    for i, day in enumerate(('20', '20', '25')):
        reg, submission = registration['cells'][i], work['cells'][i]
        assert '3月10日' in reg['text'] and '3月3日' not in reg['text']
        assert f'3月{day}日' in submission['text'] and '报名表' not in submission['quote']
    assert not registration['cells'][3]['quote'] and not work['cells'][3]['quote']


def test_deadlines_on_same_line_preserve_separate_original_offsets(client):
    texts = ['🍃 报名截止：2027年3月10日，初赛作品提交截止：2027年3月20日。',
             '🍃 报名截止：3月10日 | 作品上传截止：3月20日',
             '请于3月10日前报名，3月20日前提交作品。',
             '报名时间：3月10日 截止。作品提交延期至3月20日。']
    files = [upload(client, f'公告{i}', text) for i, text in enumerate(texts)]
    rows = run(client, *files, fields=['报名截止时间', '提交截止'])['rows']
    for row, expected, unrelated in zip(rows, ('10日', '20日'), ('20日', '10日')):
        for text, cell in zip(texts, row['cells']):
            assert expected in cell['quote'] and unrelated not in cell['quote']
            assert text.encode('utf-16-le')[cell['offset'] * 2:].decode('utf-16-le').startswith(cell['quote'])


def test_deadlines_exclude_opening_and_separate_follow_up_actions(client):
    opening = upload(client, '开放', '报名系统将于2027年3月3日前开放。2027年3月8日前公布报名结果。')
    combined = upload(client, '同一行', '报名开始时间改为2027年3月3日，截止时间为2027年3月10日，'
                      '后续请于3月25日前上传作品。')
    short = upload(client, '短日期', '报名时间：2027年3月1日至10日。作品提交截止为3月25日。')
    registration, work = run(client, opening, combined, short, fields=['报名截止', '提交截止'])['rows']
    assert not registration['cells'][0]['quote'] and not work['cells'][0]['quote']
    end = registration['cells'][1]
    assert '3月10日' in end['text'] and '3月3日' not in end['text'] and '3月25日' not in end['quote']
    assert '3月25日' in work['cells'][1]['text'] and '3月10日' not in work['cells'][1]['quote']
    assert registration['cells'][2]['quote'] == '报名时间：2027年3月1日至10日。'


def test_corrected_dates_and_adjacent_stages_keep_exact_original_quotes(client):
    statements = [
        '报名截止：2026年12月22日，现调整至2026年12月26日（周六）下午5点半。',
        '报名截止：2026年12月22日17:00（北京时间）。现变更至2026年12月26日17:30。',
    ]
    rows = ['🍃 报名截止：2026年12月22日17:00' + gap + '作品上传截止：2026年12月25日18:00。'
            for gap in ('、', ' ')]
    texts = statements + rows
    files = [upload(client, f'甲{i}', notice) for i, notice in enumerate(texts)]
    registration, submission = run(client, *files, fields=['报名截止', '提交截止'])['rows']
    for i, original in enumerate(statements):
        cell = registration['cells'][i]
        assert cell['quote'] == original
        assert '26日' in cell['text'] and '22日' not in cell['text']
    for i, notice in enumerate(rows, 2):
        for row, target, other in ((registration, '22日', '25日'), (submission, '25日', '22日')):
            cell = row['cells'][i]
            assert target in cell['quote'] and other not in cell['quote']
            assert notice.encode('utf-16-le')[cell['offset'] * 2:].decode('utf-16-le').startswith(cell['quote'])


def test_revised_opening_does_not_outrank_half_hour_deadline(client):
    opening = '报名开始时间从2026年12月22日延期至2026年12月26日。'
    ending = '请于2026年12月28日（周一）下午5点半前完成报名。'
    a, b = upload(client, '甲', opening), upload(client, '乙', opening + ending)
    left, right = run(client, a, b, fields=['报名截止'])['rows'][0]['cells']
    assert not left['quote'] and right['quote'] == ending


def test_no_evidence_skips_model_and_suppresses_private_fields(client, monkeypatch):
    monkeypatch.setattr(main.deepseek, 'completion', lambda *_: pytest.fail('no relevant quotes'))
    first = upload(client, '甲', '提交材料：身 份 证复印件。\n提交材料：abc@example.org。')
    second = upload(client, '乙', '提交材料：手机号 13000000000。')
    result = run(client, first, second, useModel=True)
    assert not result['usedModel'] and '跳过' in result['notice']
    assert all(not cell['quote'] for row in result['rows'] for cell in row['cells'])
    blocked = upload(client, '证书编号 A', '提交材料：演示视频。')
    assert client.post(PATH, json=selection(first, blocked, useModel=True)).status_code == 403


def test_scope_state_and_input_limits(client, monkeypatch):
    monkeypatch.setattr(main.deepseek, 'completion', lambda *_: pytest.fail('invalid request contacted provider'))
    a = upload(client, '春晖杯', '提交材料：视频')
    b = upload(client, '冬雪杯', '提交材料：论文')
    partial = upload(client, '长文', '材料' * 31000)
    other = upload(client, '春晖杯', '提交材料：简历', bid='study')
    for params, status in [
        (selection(a), 422), (selection(a, a), 422), (selection(a, b, a, b, a), 422),
        (selection(a, partial), 422), (selection(a, other), 404),
        (selection(a, b, fields=['  ']), 422), (selection(a, b, fields=['PPT', 'ppt']), 422),
        (selection(a, b, fields=['x' * 33]), 422), (selection(a, b, fields=list('123456789')), 422),
        (selection(a, b, fields=['我的密码']), 403), (selection(a, b, useModel='true'), 422),
        (selection(a, dict(b, version=2)), 409),
    ]:
        assert client.post(PATH, json={'useModel': True, **params}).status_code == status
    with TestClient(main.app) as stranger:
        assert stranger.post(PATH, json=selection(a, b)).status_code == 401
        stranger.post('/api/bootstrap').raise_for_status()
        stranger.put('/api/libraries', json={'id': 'life', 'name': '其他空间'}).raise_for_status()
        assert stranger.post(PATH, json=selection(a, b)).status_code == 404
    path = f"/api/knowledge/life/files/{b['id']}"
    updated = client.put(path, json={'title': '冬雪杯', 'kind': 'notice', 'version': 1, 'text': '提交材料：海报'}).json()
    assert client.post(PATH, json=selection(a, b)).status_code == 409
    changed = run(client, a, updated)
    assert '海报' in str(changed) and '论文' not in str(changed)
    client.delete(path + '?version=2').raise_for_status()
    assert client.post(PATH, json=selection(a, updated)).status_code == 404


def test_uses_only_permitted_evidence_with_explicit_consent(client, monkeypatch):
    a = upload(client, '资料甲', '提交材料：论文。\n提交材料：禁止 学号123。\n提交材料：演示。\n'
                                 '提交材料：禁止 财务。\n提交材料：禁止 ' + '甲' * 700 + '身份证。')
    b = upload(client, '资料乙', '提交材料：附件。\n不相关内容绝不发送。')
    upload(client, '资料丙', '提交材料：绝不发送。')

    def provider(messages):
        raw = messages[1]['content']
        assert all(secret not in raw for secret in ('禁止', '绝不发送', '资料甲', '资料乙', a['id'], b['id']))
        data = json.loads(raw)
        assert data['fields'] == ['提交材料']
        assert data['documents'] == [[['提交材料：论文。', '提交材料：演示。']], [['提交材料：附件。']]]
        return '{"choices":[[2],[1]],"summary":"任意生成的内容"}', 'fake'

    monkeypatch.setattr(main.deepseek, 'completion', provider)
    result = run(client, a, b, fields=['提交材料'], useModel=True)
    assert result['usedModel'] and '跳过' in result['notice']
    assert result['rows'][0]['cells'][0]['quote'] == '提交材料：演示。'
    assert '任意生成的内容' not in str(result) and '禁止' not in str(result)


def test_model_budget_and_invalid_choices_never_supply_answer_text(client, monkeypatch):
    fields = list('甲乙丙丁戊己庚辛')
    source = '\n'.join(key + str(i) + '填' * 235 for i in range(3) for key in fields)
    a = upload(client, '资料甲', source)
    b = upload(client, '资料乙', source)
    expected = run(client, a, b, fields=fields)['rows']
    for answer in ('not-json', '{"choices":[[1],[1]]}', json.dumps({'choices': [[True] * 8] * 2}),
                   json.dumps({'choices': [[4] * 8] * 2}), None):
        def provider(messages):
            for doc in json.loads(messages[1]['content'])['documents']:
                assert len(doc) == 8 and all(doc)
                assert sum(len(s) for options in doc for s in options) <= 2400
            if answer is None:
                raise HTTPException(503, '模拟未配置密钥')
            return answer, 'fake'
        monkeypatch.setattr(main.deepseek, 'completion', provider)
        result = run(client, a, b, fields=fields, useModel=True)
        assert not result['usedModel'] and '本地' in result['notice'] and result['rows'] == expected


@pytest.mark.parametrize('operation', ['edit', 'delete', 'revoke'])
def test_does_not_return_stale_results_during_model_call(client, monkeypatch, operation):
    a = upload(client, '资料甲', '提交材料：健康证明')
    b = upload(client, '资料乙', '提交材料：论文')
    access = {'health': True, 'finance': False, 'relationship': False}
    client.put('/api/permissions', json=access).raise_for_status()

    def change(messages):
        path = f"/api/knowledge/life/files/{a['id']}"
        if operation == 'edit':
            client.put(path, json={'title': '新版', 'kind': 'notice', 'version': 1, 'text': '已取消'}).raise_for_status()
        elif operation == 'delete':
            client.delete(path + '?version=1').raise_for_status()
        else:
            client.put('/api/permissions', json=dict(access, health=False)).raise_for_status()
        return '{"choices":[[1],[1]]}', 'fake'

    monkeypatch.setattr(main.deepseek, 'completion', change)
    response = client.post(PATH, json=selection(a, b, fields=['提交材料'], useModel=True))
    assert response.status_code == (404 if operation == 'delete' else 409)
    assert '健康证明' not in response.text
