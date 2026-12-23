"""In-process, bounded retrieval over the caller's *already authorized* lines.

Keep only the public encoder in memory. Source text, queries and embeddings
never become a second index that could outlive a deletion or permission change.
"""
from functools import lru_cache
import logging
import os
import re
import threading
import unicodedata

import setup_semantic

_LOG = logging.getLogger(__name__)
_GATE = threading.Semaphore(1)
# Domain concepts also provide a lightweight offline fallback without ONNX.
_CONCEPTS = tuple(re.compile(pattern) for pattern in (
    '组团|组队|一起组|每队|每支队伍|团队人数|队伍人数|队员|队伍规模|结伴参赛',
    '几位|几人|多少人|人数|几个同学|(?:至多|最多|限|不超过).{0,5}人',
    '应届|离校|毕业|拿学位|大四|最后一学年',
    '报销|补贴|发票|票据|差旅|车票|费用凭证|交通费|经费',
    '答辩|现场陈述|路演|现场展示|口头报告|现场汇报',
    '地点|在哪|哪里|会场|会议室|教室|报告厅|地址|哪栋楼|怎么走',
    '获奖|得奖|奖励|学分|奖金|表彰|荣誉|奖品',
    '复赛|晋级|下一轮|入围|下一阶段|进决赛',
    '提交材料|源代码|项目源码|操作录像|材料清单|演示视频|哪些材料|提交文件|交哪些',
    '导师|指导老师|指导教师|带队老师|领队',
    '联系方式|联系电话|联系谁|如何联系|咨询渠道|咨询电话|找谁问',
    '跨院|跨校|跨系|其他学院|别的学校|不同专业|别的院',
    '住宿|酒店|宾馆|住哪|住的地方',
    '失物|招领|认领|捡到|丢了|遗失|拾到|寻物',
    '离开宿舍|外宿|夜不归宿|住校外|回家住|不回寝|不回宿舍|在外过夜|离寝|晚归',
    '缓测|免测|体测|体育测试|体能测试|体质测试|体育补测',
    '素食|素菜|不吃肉|无肉|纯素|吃素|素餐|素斋',
    '补考|重考|上次没考过|挂科|考试不及格|重新考试|重修考试',
    '借阅|还书|借书|外借|续借|借的书|再借|图书超期|书能借',
    '英语角|英语会话|英文会话|英语对话|英[文语]口语|英文交流|英语交流',
    '线上|远程|线上参加|不用到场|在家参加|网络参赛',
    '线下|到场|亲自去|现场参加|当面',
    '证书|奖状|证明材料|获奖证明',
    '截止|最晚|最后一天|最后期限|来得及|关门|交件',
))
_QUESTION = re.compile(r'[?？]|哪里|哪些|哪一|哪天|何时|能否|能不能|多少|几位|哪个|可否|怎么|什么|查查|查找|找一下|查询|请问|是否|可以|帮我找|去哪|几时|多长时间')


_LOST = re.compile('失物|招领|认领|捡到|丢失|丢了|遗失|掉了|弄丢|拾到|寻物|挂失|不见了|补办')
_OBJECTS = tuple(re.compile(pattern) for pattern in (
    '校园卡|一卡通|饭卡|餐卡', '钥匙|锁匙', '手机|移动电话', '电脑|笔记本计算机',
    '学生证|学生手册', '身份证|居民证', '耳机|耳麦', '门禁卡|门卡', '钱包|钱夹', '水杯|保温杯',
))


def lost_items(query):
    """Items named in a lost-property query constrain both retrieval paths."""
    if not _LOST.search(query):
        return set()
    return {index for index, item in enumerate(_OBJECTS) if item.search(query)}


def mismatched_items(wanted, passage):
    # A generic lost-and-found desk can help with anything. Instructions
    # for replacing another specific credential are not interchangeable.
    if not wanted or not _LOST.search(passage):
        return False
    mentioned = lost_items(passage)
    return bool(mentioned and wanted.isdisjoint(mentioned))


def concepts(text):
    return {i for i, pattern in enumerate(_CONCEPTS) if pattern.search(text)}


def should_expand(query):
    return 4 <= len(query.strip()) <= 300 and bool(_QUESTION.search(query) or concepts(query))


@lru_cache(maxsize=1)
def encoder():
    directory = setup_semantic.location()
    if os.getenv('QIYU_SEMANTIC', 'auto') == 'off' or not directory.is_dir():
        return None
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        setup_semantic.validate_local(directory, setup_semantic.FILES)
        tokenizer = Tokenizer.from_file(str(directory / 'tokenizer.json'))
        tokenizer.enable_truncation(max_length=196)
        tokenizer.enable_padding()
        settings = ort.SessionOptions()
        settings.intra_op_num_threads = 2
        settings.inter_op_num_threads = 1
        settings.add_session_config_entry('session.intra_op.allow_spinning', '0')
        session = ort.InferenceSession(str(directory / 'model_quantized.onnx'),
                                       sess_options=settings, providers=['CPUExecutionProvider'])

        def encode(strings):
            tokens = tokenizer.encode_batch(strings)
            inputs = {key: np.asarray([getattr(row, attr) for row in tokens], dtype=np.int64)
                      for key, attr in [('input_ids', 'ids'), ('attention_mask', 'attention_mask'),
                                        ('token_type_ids', 'type_ids')]}
            cls = session.run(['last_hidden_state'], inputs)[0][:, 0, :]
            return cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-8)
        return encode
    except Exception as exc:
        _LOG.warning('Local encoder offline (%s)', type(exc).__name__)
        return None


def scores(query, passages):
    """Return a conservative relevance bonus, with no forced nearest match."""
    if not passages:
        return []
    query = unicodedata.normalize('NFC', query.strip())[:300]
    # The encoder tokenizes Chinese and ASCII question marks differently.
    if re.search(r'[\u3400-\u9fff]', query) and query.endswith('?'):
        query = query[:-1] + '？'
    q_terms = concepts(query)
    counts = [len(q_terms & concepts(p)) for p in passages]
    bonuses = [min(count * 3, 7) for count in counts]
    with _GATE:
        embed = encoder()
        if not embed:
            return bonuses
        try:
            vec = embed([query])[0]
            borderline = []
            for start in range(0, len(passages), 10):
                batch = passages[start:start + 10]
                vectors = embed(batch)
                for j, similarity in enumerate(vectors @ vec):
                    pos = start + j
                    # Secondary semantic expansion should not turn an unrelated
                    # personal question into a disclosure of the nearest file.
                    if similarity >= (.42 if counts[pos] else .54):
                        bonuses[pos] += round((float(similarity) - .38) * 24, 3)
                    elif similarity >= .50 and query.endswith('？'):
                        borderline.append((float(similarity), pos))
            # Quantization, padding and the last token can all change cosine
            # slightly. Recheck at most three borderline pairs independently.
            # A second reading must still pass the unmodified threshold.
            if borderline:
                plain = embed([query.rstrip('？')])[0]
                for _, pos in sorted(borderline, reverse=True)[:3]:
                    similarity = float(embed([passages[pos]])[0] @ plain)
                    if similarity >= .54:
                        bonuses[pos] += round((similarity - .38) * 24, 3)
        except Exception as exc:
            _LOG.warning('Local retrieval fell back to terms (%s)', type(exc).__name__)
    return bonuses


def windows(text):
    # Always preserve offsets into the original, including surrogate pairs.
    for start in range(0, len(text), 154):
        piece = text[start:start + 182]
        if piece.strip():
            yield start, piece
        if start + 182 >= len(text):
            return


def best_matches(query, documents):
    """Map each document to its best approved original window. Round-robin
    sampling keeps a large first file from consuming the entire inference budget.
    """
    if not documents or len(query.strip()) < 3:
        return {}
    pool = []
    wanted = lost_items(query)
    q_terms = concepts(query)
    for identifier, spans in documents:
        options = []
        for index, text in spans:
            if not text or text == '…' or mismatched_items(wanted, text):
                continue
            for start, piece in windows(text):
                boost = len(q_terms & concepts(piece))
                options.append((boost, index, start, piece))
        if options:
            options.sort(key=lambda row: -row[0])
            pool.append((identifier, options[:12]))
    pool.sort(key=lambda row: -row[1][0][0])
    choices = [(key, spans[i]) for i in range(12) for key, spans in pool if i < len(spans)][:80]
    values = scores(query, [item[-1] for _, item in choices])
    best = {}
    for (key, (_, index, offset, text)), score in zip(choices, values):
        if score > 0 and score > best.get(key, (0,))[0]:
            best[key] = (score, index, offset, text)
    if not best:
        return {}
    floor = max(best.values(), key=lambda item: item[0])[0] * .68
    return {key: row for key, row in best.items() if row[0] >= floor}
