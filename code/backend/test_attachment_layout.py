"""Reading order, merged columns, grounding and unavailable cells."""
from io import BytesIO
from zipfile import ZipFile

import pytest

import attachment_layout as layout
import knowledge
from test_knowledge_workspace import upload
from test_memory import client, send

TABLE = [
    ('赛项名称', '报名截止', '作品提交截止', '组队人数'),
    ('飞鱼杯', '2027年4月2日 13:00', '2027年4月12日 18:00', '2-3人'),
    ('石竹杯', '2027年4月5日 17:00', '2027年4月15日 20:00', '1-2人'),
]
CERT = """【图 1 · 附件一初赛证书】
荣誉证书
获奖项目：青竹计划
奖项等级：省级二等奖
颁发单位：春山组委会
【图 2 · 附件二决赛证书】
荣誉证书
获奖项目：银杏课程
奖项等级：校级一等奖
颁发单位：东林学院"""


def boxes(table):
    return [layout.Box(j*300, i*50, j*300+len(s)*12, i*50+20, s)
            for j in range(len(table[0])) for i,row in enumerate(table) if (s := row[j])]


def formatted():
    return layout.render(layout.visual_rows(boxes(TABLE)), 'bad')


def test_column_order_blank_and_unrelated_headings():
    lines = formatted().splitlines()
    assert '赛项名称：飞鱼杯；报名截止：2027年4月2日 13:00；作品提交截止：2027年4月12日 18:00' in lines[1]
    assert '石竹杯' in lines[2] and '2-3人' not in lines[2]
    empty = [TABLE[0], ('甲杯', '', '2027年3月10日', '4人')]
    parsed = layout.render(layout.visual_rows(boxes(empty)), '')
    assert '报名截止：' not in parsed and '作品提交截止：2027年3月10日' in parsed
    assert layout.render(layout.visual_rows(boxes([('尊敬的同学', '您好'), ('附件', '通知')])), '原文') == '原文'


def test_ocr_backends_keep_position_and_plain_fallback():
    fields = [('获奖项目', '青竹计划'), ('奖项等级', '省级二等奖'), ('颁发单位', '春山组委会')]
    expected = '获奖项目：青竹计划\n奖项等级：省级二等奖\n颁发单位：春山组委会'
    words = boxes(fields)
    windows = 'QY1\n' + '\n'.join(f'{i}\t{w.x}\t{w.y}\t50\t20\t{w.text}' for i, w in enumerate(words))
    tess = 'level\tpage_num\n' + '\n'.join(
        f'5\t1\t1\t1\t{i}\t1\t{w.x}\t{w.y}\t50\t20\t98\t{w.text}' for i,w in enumerate(words))
    rapid = [([[w.x, w.y], [w.right, w.y], [w.right, w.bottom], [w.x,w.bottom]],w.text,.95) for w in words]
    assert layout.tsv(windows, windows=True) == layout.tsv(tess) == layout.polygons(rapid) == expected
    assert layout.tsv('QY1', windows=True) == ''
    assert layout.tsv('一 行 原 文', windows=True) == '一行原文'


def test_caption_uses_nearby_column():
    rows = layout.visual_rows([layout.Box(8, 30, 160, 52, '附件一初赛证书'),
                               layout.Box(280, 30, 370, 52, '附件二决赛证书')])
    assert layout.caption(rows, (6, 30, 240, 432), 500) == '附件一初赛证书'
    assert layout.caption(rows, (274, 30, 480, 432), 500) == '附件二决赛证书'
    assert layout.caption(rows, (0, 0, 500, 432), 500) == ''
    assert layout.caption(rows, (6, 30, 240, 237), 500) == ''


def word_table():
    out = BytesIO()
    ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    xml = f'<w:document xmlns:w="{ns}"><w:body><w:tbl>'
    for ri,row in enumerate([('赛项', '组别', '报名截止'), ('云溪杯','甲组','2027年5月8日'),
                             ('','乙组','2027年5月9日'), ('','丙组','2027年5月10日')]):
        xml += '<w:tr>'
        for ci, value in enumerate(row):
            merge = (['', '<w:vMerge w:val="restart"/>', '<w:vMerge/>', ''][ri] if not ci else '')
            xml += f'<w:tc><w:tcPr>{merge}</w:tcPr><w:p><w:r><w:t>{value}</w:t></w:r></w:p></w:tc>'
        xml += '</w:tr>'
    with ZipFile(out, 'w') as z:
        z.writestr('word/document.xml', xml+'</w:tbl></w:body></w:document>')
    return knowledge.parse_file('赛事.docx', out.getvalue())['text']


def test_explicit_word_merge_only_and_right_group(client):
    text = word_table()
    assert '赛项：云溪杯；组别：乙组' in text and '赛项：云溪杯；组别：丙组' not in text
    upload(client, '竞赛分组表', text)
    result = send(client, '云溪杯乙组报名截止是哪天？')[0].json()
    assert '05月09日' in result['text'] and '05月08日' not in result['text']
    assert '甲组' not in result['knowledgeSources'][0]['quote']


@pytest.mark.parametrize('q,good,bad', [
    ('飞鱼杯的报名截止时间？', '04月02日', '石竹杯'),
    ('石竹杯的作品提交截止时间？', '04月15日', '飞鱼杯'),
    ('石竹杯最多几个人？', '1-2人', '飞鱼杯')])
def test_query_by_event_scopes_original_to_one_row(client, q, good, bad):
    upload(client, '校内汇总表', formatted())
    value = send(client, q)[0].json()
    assert good in value['text'], value
    assert bad not in value['knowledgeSources'][0]['quote']


@pytest.mark.parametrize('q,good,bad', [
    ('青竹计划获得了什么奖？', '省级二等奖', '银杏课程'),
    ('决赛证书的颁发单位是哪？', '东林学院', '春山组委会'),
    ('银杏课程的奖项等级是什么？', '校级一等奖', '青竹计划')])
def test_certificate_query_by_caption_or_name(client, q, good, bad):
    upload(client, '附件汇总', CERT, kind='award')
    value = send(client, q)[0].json()
    assert good in value['text'], value
    assert bad not in value['knowledgeSources'][0]['quote']


def test_hidden_and_ambiguous_rows_never_prove_a_claim(client):
    upload(client, '测试表', formatted().replace('赛项名称：飞鱼杯', '手机号：13800000000；赛项名称：飞鱼杯'))
    assert '04月02日' not in send(client, '飞鱼杯的报名截止时间？')[0].json()['text']
    assert not layout.exact_answer('附件汇总获得什么奖', [{'quote': CERT, 'title': '附件汇总'}])


def test_repeated_figure_numbers_keep_page_and_caption(client):
    part1, part2 = CERT.split('【图 2')
    text = '【第 1 页】\n' + part1 + '【第 2 页】\n【图 1' + part2
    upload(client, '双页证书集', text, kind='award')
    for prompt in ('银杏课程的奖项等级是什么？', '第2页图1是什么奖？'):
        answer = send(client, prompt)[0].json()
        assert '校级一等奖' in answer['text']
        quote = answer['knowledgeSources'][0]['quote']
        assert '【第 2 页】' in quote and '【图 1 · 附件二决赛证书】' in quote
        assert '青竹计划' not in quote and '第 1 页' not in quote


def test_focus_keeps_table_page_and_discards_other_rows(client):
    text = '【第 1 页】\n招生说明。\n【第 2 页】\n' + formatted()
    upload(client, '多页赛程', text)
    result = send(client, '石竹杯最多几个人？')[0].json()
    assert '1-2人' in result['text']
    quote = result['knowledgeSources'][0]['quote']
    assert '【第 2 页】' in quote and '飞鱼杯' not in quote


def test_geometry_failure_keeps_bounded_text_and_closes_layer(monkeypatch):
    import pdf_extract
    class Page:
        closed = False
        def get_textpage(self): return self
        def get_text_bounded(self): return ' 页面正文\n报名须知'
        def count_chars(self): return 8
        def get_rotation(self): return 0
        def get_size(self): return (900, 1400)
        def get_charbox(self, i): raise ValueError('no coordinates')
        def close(self): self.closed = True
    page = Page()
    monkeypatch.setattr(pdf_extract.pdf.raw, 'FPDFText_GetUnicode', lambda *args: ord('页'))
    assert pdf_extract._visible_text(page) == ('页面正文\n报名须知', [])
    assert page.closed
