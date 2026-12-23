"""Grounding and privacy checks, including installations without a model."""
import pytest
import semantic_retrieval as sr
from test_memory import client
from test_knowledge_workspace import upload


def query(client, text, bid='life'):
    res = client.post(f'/api/knowledge/{bid}/search', json={'query': text})
    assert res.status_code == 200
    return res.json()['items']


def test_no_embedding_required_for_common_domain_terms(client, monkeypatch):
    monkeypatch.setattr(sr, 'encoder', lambda: None)
    doc = upload(client, '说明甲', '【第 2 页】\n答辩在汇智楼一楼会议室举行。', kind='other')
    upload(client, '说明乙', '答辩在体育馆旁。', bid='study')
    row, = query(client, '现场陈述要去哪个地点？')
    assert row['id'] == doc['id'] and row['semantic']
    assert '汇智楼' in row['hit']['quote'] and row['hit']['page'] == 2


def test_expansion_never_includes_hidden_lines(client, monkeypatch):
    upload(client, '资料甲', '联系我 user@example.org 答辩地址在这里。\n答辩地点为教学楼。')
    seen = []
    monkeypatch.setattr(sr, 'scores', lambda q, docs: seen.extend(docs) or [1] * len(docs))
    result, = query(client, '现场陈述去哪个地点？')
    assert '教学楼' in result['hit']['quote']
    assert seen and not any('@' in s for s in seen)
    assert not query(client, '现场陈述去哪个地点？', 'study')


def test_search_prefers_literal_match_and_handles_change(client):
    doc = upload(client, '说明甲', '答辩在汇智楼一楼会议室举行。')
    upload(client, '说明乙', '现场陈述的场地在报告厅。')
    row, = query(client, '汇智楼')
    assert row['id'] == doc['id'] and not row.get('semantic')
    assert not query(client, '海水为什么是蓝色的？')


def test_unrelated_text_does_not_force_nearest_document():
    docs = [('A', [(0, '七号楼上午七点供应早餐。')])]
    assert not sr.best_matches('十进制怎样转换为八进制？', docs)


def test_installed_model_handles_different_words():
    if sr.encoder() is None:
        pytest.skip('optional local ONNX model not installed')
    docs = [('A', [(0, '借阅图书最长保留三十天。')]), ('B', [(0, '社团宣传册已印好。')])]
    assert list(sr.best_matches('书能借多久再还？', docs))[0] == 'A'


def test_missing_provider_shows_original_without_inference(client):
    from test_memory import send
    upload(client, '答辩地点', '答辩在汇智楼三层会议室举行。', kind='other')
    upload(client, '个人记录', '答辩在南楼。', kind='other', bid='study')
    reply = send(client, '现场陈述要去哪个地点？')[0]
    assert reply.status_code == 200
    body = reply.json()
    assert '原文' in body['text'] and '汇智楼' in body['text'] and '南楼' not in str(body)
    assert body['provider'] == 'local-knowledge' and body['knowledgeSources'][0]['title'] == '答辩地点'


def test_question_mark_equivalence_and_irrelevant_title(client):
    first = upload(client, '材料01', '食堂二楼提供清真窗口和素食套餐。', kind='other')
    upload(client, '材料02', '周末校园服务。', kind='other')
    for punctuation in ('？', '?'):
        result = query(client,'不吃肉的同学在哪层吃饭'+punctuation)
        assert result[0]['id'] == first['id']


def test_spaced_ocr_secrets_cannot_enter_model_or_retrieval(client, monkeypatch):
    import main
    import knowledge
    upload(client, '答辩资料', '答辩在汇智楼三层。\n参赛学 号 １２３４５６７８。\n答辩联系人 a ＠ example ． org。')
    seen = []
    monkeypatch.setattr(sr, 'scores', lambda q, docs: seen.extend(docs) or [1] * len(docs))
    with main.db() as c:
        who = c.execute('SELECT owner FROM knowledge_files').fetchone()[0]
        files = knowledge.evidence(c, who, 'life', '答辩在哪里举行？', lambda x: True)
    assert '汇智楼' in files[0]['quote']
    assert all(t not in str((seen, files)) for t in ('example', '１２３４５６７８'))
    assert knowledge.file_line_allowed('甲' * 59990 + '星帆杯', lambda _: True)
    assert not knowledge.file_line_allowed('不可 外传', lambda text: '不可外传' not in text)


@pytest.mark.parametrize('punctuation', ('？', '?', ''))
def test_boundary_does_not_depend_on_final_question_mark(punctuation):
    if sr.encoder() is None:
        pytest.skip('optional local ONNX model not installed')
    examples = [('shelf', [(0, '违规占座的物品将统一移交图书馆总服务台。')]),
                ('card', [(0, '门禁卡损坏请携带旧卡到信息中心更换。')])]
    assert list(sr.best_matches('留在自习位上的书被收走了，去哪取' + punctuation, examples)) == ['shelf']
    assert not sr.best_matches('电脑鼠标突然卡住了怎么办' + punctuation, examples)


@pytest.mark.parametrize('object_name', ['宿舍钥匙', '手机', '电脑', '身份证', '耳机', '学生证'])
def test_lost_objects_are_not_interchangeable(client, object_name):
    import main
    import knowledge
    upload(client, '挂失办法', '遗失校园卡应先在自助终端办理挂失，再申请补卡。', kind='other')
    q = f'校园里丢了{object_name}去哪里找？'
    with main.db() as c:
        who = c.execute('SELECT owner FROM knowledge_files').fetchone()[0]
        assert not knowledge.evidence(c, who, 'life', q, lambda _: True)
        assert knowledge.evidence(c, who, 'life', '饭卡丢了怎么处理？', lambda _: True)
    assert not query(client, q)
    general = upload(client, '失物招领', '捡到的物品统一交给保卫处，失主可现场认领。', kind='other')
    found = query(client, q)
    assert [r['id'] for r in found] == [general['id']]


def test_conversation_club_does_not_match_exam(client, monkeypatch):
    monkeypatch.setattr(sr, 'encoder', lambda: None)
    item = upload(client, '本周活动', '英语角活动逢周三晚在湖畔广场举行。', kind='other')
    upload(client, '考试', '英语四级考试准考证需提前下载。', kind='other')
    assert [i['id'] for i in query(client, '想练英语口语去哪里集合？')] == [item['id']]
