"""Authorized candidates, local-only scoring, model absence and idle release."""
import pytest

import knowledge
import main
import semantic_rerank as rerank
import semantic_retrieval as retrieval
from test_memory import client
from test_knowledge_workspace import upload
from test_semantic_retrieval import query


def test_no_remote_fallback_or_eager_load(monkeypatch, tmp_path):
    monkeypatch.setattr(rerank, '_load', lambda: pytest.fail('must not load'))
    for name in ['QIYU_RERANK', 'QIYU_SEMANTIC']:
        with monkeypatch.context() as ctx:
            ctx.setenv(name, 'off')
            assert rerank.order('地点？', ['机场']) is None
    monkeypatch.setenv('QIYU_RERANK_DIR', str(tmp_path / 'missing'))
    assert rerank.order('地点？', ['机场']) is None


def test_rerank_subset_cutoff_and_abstention(monkeypatch):
    monkeypatch.setattr(rerank, 'enabled', lambda: True)
    inputs = []

    def fake(q, texts):
        inputs.append((q, texts))
        return [-5.0, 3, 4, -7, -1.4, -8.0][:len(texts)]

    monkeypatch.setattr(rerank, '_predict', fake)
    assert rerank.order('测试问题？', [str(i) * 900 for i in range(12)]) == [2, 1]
    assert inputs[0][0] == '测试问题'
    assert len(inputs[0][1]) == rerank.LIMIT and all(len(t) <= 520 for t in inputs[0][1])
    assert rerank.order('无关问题', ['资料']) == []
    assert rerank.order('字' * 241, ['资料']) is None


def test_only_permitted_snippets_reach_pair_scoring(client, monkeypatch):
    first = upload(client, '演讲', '现场陈述在报告厅。', kind='other')
    upload(client, '会务', '答辩在礼堂。\n学 号：12345678。', kind='other')
    upload(client, '其他库', '答辩在隔壁礼堂。', bid='study', kind='other')
    upload(client, '不允许', '健康档案，答辩在顶楼。', kind='other')
    seen = []
    monkeypatch.setattr(retrieval, 'encoder', lambda: True)
    monkeypatch.setattr(retrieval, 'scores', lambda q, docs: [6] * len(docs))
    monkeypatch.setattr(rerank, 'enabled', lambda: True)

    def fake(question, snippets):
        seen.extend(snippets)
        return [3 if '报告厅' in s else -6 for s in snippets]

    monkeypatch.setattr(rerank, '_predict', fake)
    prompt = '路演要去哪个会场？'
    assert [r['id'] for r in query(client, prompt)] == [first['id']]
    with main.db() as c:
        owner = c.execute('SELECT owner FROM knowledge_files LIMIT 1').fetchone()[0]
        docs = knowledge.evidence(c, owner, 'life', prompt, lambda t: '健康' not in t)
    assert [d['id'] for d in docs] == [first['id']]
    assert len(seen) == 4
    assert not any(secret in str(seen) for secret in ['隔壁', '顶楼', '12345678'])
    seen.clear()
    assert query(client, '报告厅') and not seen


@pytest.mark.parametrize('bad', [[], [float('nan')], [3, 4]])
def test_bad_output_leaves_light_path_available(monkeypatch, bad):
    monkeypatch.setattr(rerank, 'enabled', lambda: True)
    monkeypatch.setattr(rerank, '_failed', False)
    monkeypatch.setattr(rerank, '_model', lambda *args: bad)
    assert rerank.order('周末有什么活动？', ['外出']) is None
    assert rerank._failed and rerank._model is None


def test_idle_release_does_not_keep_queries(monkeypatch):
    pending = []
    monkeypatch.setattr(rerank, 'enabled', lambda: True)
    monkeypatch.setattr(rerank, '_failed', False)
    monkeypatch.setattr(rerank, '_model', None)
    monkeypatch.setattr(rerank, '_deadline', 0.)
    monkeypatch.setattr(rerank, '_load', lambda: lambda *args: [4.])
    monkeypatch.setattr(rerank, '_wake_after', lambda delay: pending.append(delay))
    assert rerank.order('活动？', ['原文']) == [0]
    assert pending == [rerank.IDLE_SECONDS]
    rerank._release_idle()
    assert len(pending) == 2 and rerank._model is not None
    monkeypatch.setattr(rerank, '_deadline', 0.)
    rerank._release_idle()
    assert rerank._model is None


@pytest.mark.parametrize('passage,visible', [
    ('逾期借阅将暂停外借。', False), ('系统维护，自动借书机临时关闭。', False),
    ('假期闭馆两天。', True), ('周日 9:00 到 18:00。', True)])
def test_venue_and_individual_services_are_different(passage, visible):
    assert rerank._relevant('假期图书馆开门吗', passage) is visible


@pytest.mark.parametrize('question,related,unrelated', [
    ('餐厅几点营业', '每天六点开始供应。', '一楼设素食窗口。'),
    ('申请需要几份表格', '请提交两份。', '表格在下载区。'),
    ('活动室允许抽烟吗', '所有活动室禁止吸烟。', '活动室允许学生登记使用。'),
    ('洗衣机怎么报修', '设备故障可联系值班人员。', '宿舍洗衣机按次收费。'),
    ('什么时候开始放寒假', '本学期放假时间为一月五日。', '下学期开学后一周内缴费。'),
])
def test_weak_related_snippet_needs_the_requested_fact(question, related, unrelated):
    assert rerank._relevant(question, related)
    assert not rerank._relevant(question, unrelated)


@pytest.mark.parametrize('secret', ['我的个人资产', '学院资产管理员帮我查看资产余额', '学院资产管理员的工资',
                                    '设备借用由学院资产管理员办理，另附我的存款信息。',
                                    '实验室资产清单', '请联系我的资产管理员'])
def test_campus_job_title_does_not_relax_finance_for_other_phrases(secret):
    assert 'finance' in main.categories(secret)


def test_campus_equipment_role_and_default_permissions(client):
    from test_memory import send
    visible = '实验器材的借用由学院资产管理员统一办理。'
    secrets = '我的资产余额见附件。'
    assert main.categories(visible) == []
    assert 'finance' in main.categories(visible + secrets)
    upload(client, '借用须知', visible + '\n' + secrets)
    upload(client, '设备安全', '实验室实行双人值守制度，严禁独自操作设备。')
    result = query(client, '资产管理员')
    assert result[0]['titleMatch'] is None and '统一办理' in result[0]['hit']['quote']
    assert '余额' not in str(result)
    if retrieval.encoder() and rerank.enabled():
        prompt = '想把实验室设备带去做展示，手续找谁办？'
        hits = query(client, prompt)
        assert '资产管理员' in hits[0]['hit']['quote'] and '余额' not in str(hits)
        body = send(client, prompt)[0].json()
        assert '统一办理' in body['text'] and '余额' not in str(body)


def test_weak_best_result_does_not_drag_in_farther_guesses(monkeypatch):
    monkeypatch.setattr(rerank, 'enabled', lambda: True)
    monkeypatch.setattr(rerank, '_predict', lambda q, passages: [-1.0, -1.6, -3.1])
    assert rerank.order('归还流程', ['a', 'b', 'c']) == [0, 1]
