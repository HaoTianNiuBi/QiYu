"""Optional query/passage scoring on the CPU. No document or score cache.

Inputs have already passed the library's access checks. This second pass can
discard irrelevant hits or change their order, never add another source.
"""
import logging
import math
import os
import re
import threading
import time
import unicodedata

import setup_semantic as setup

_LOG = logging.getLogger(__name__)
_LOCK = threading.Lock()
IDLE_SECONDS = 120
LIMIT = 6
_model = None
_deadline = 0.
_failed = False


def enabled():
    return (os.getenv('QIYU_SEMANTIC', 'auto') != 'off' and os.getenv('QIYU_RERANK', 'auto') != 'off'
            and not _failed and setup.rank_location().is_dir())


def _load():
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    directory = setup.rank_location()
    setup.validate_local(directory, setup.RERANK_FILES)
    tokenizer = Tokenizer.from_file(str(directory / 'tokenizer.json'))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id('<pad>'), pad_token='<pad>')
    settings = ort.SessionOptions()
    settings.intra_op_num_threads = 2
    settings.inter_op_num_threads = 1
    settings.enable_cpu_mem_arena = False
    settings.add_session_config_entry('session.intra_op.allow_spinning', '0')
    session = ort.InferenceSession(str(directory / 'model_quantized.onnx'), sess_options=settings,
                                   providers=['CPUExecutionProvider'])

    def predict(query, texts):
        tokens = tokenizer.encode_batch([(query, value) for value in texts])
        tensors = {key: np.asarray([getattr(row, attr) for row in tokens], dtype=np.int64)
                   for key, attr in [('input_ids', 'ids'), ('attention_mask', 'attention_mask')]}
        logits = session.run(['logits'], tensors)[0].reshape(-1)
        return [float(x) for x in logits]
    return predict


def _wake_after(delay):
    timer = threading.Timer(delay, _release_idle)
    timer.daemon = True
    timer.start()


def _release_idle():
    global _model
    with _LOCK:
        remaining = _deadline - time.monotonic()
        if remaining > 0:
            _wake_after(remaining)
        else:
            _model = None


def _predict(query, texts):
    global _model, _failed, _deadline
    if not enabled():
        return None
    with _LOCK:
        if _failed:
            return None
        try:
            if _model is None:
                _model = _load()
                _wake_after(IDLE_SECONDS)
            values = _model(query, texts)
            if len(values) != len(texts) or not all(math.isfinite(v) for v in values):
                raise ValueError('invalid reranker output')
            _deadline = time.monotonic() + IDLE_SECONDS
            return values
        except Exception as exc:
            _failed = True
            _model = None
            _LOG.warning('Optional local reranker unavailable (%s)', type(exc).__name__)
            return None


def order(query, passages):
    """Return candidate positions, [] for abstention or None for the light path."""
    if not passages or len(query) > 240 or not enabled():
        return None
    clean = unicodedata.normalize('NFC', query).strip().rstrip('？?')
    if not clean:
        return None
    texts = [p[:520] for p in passages[:LIMIT]]
    values = _predict(clean, texts)
    if values is None:
        return None
    # Scores are model-specific, not probabilities. Be conservative for weak
    # results unrelated to the requested action even if the entity is similar.
    eligible = [i for i, score in enumerate(values)
                if score >= -4.5 and (score >= 0 or _relevant(clean, texts[i]))]
    if not eligible:
        return []
    # A weak leading match should not bring along several much weaker guesses.
    lead = max(values[i] for i in eligible)
    floor = lead - (1.0 if lead < 0 else 3.0)
    return [i for i in sorted(eligible, key=lambda pos: -values[pos]) if values[i] >= floor]


_FACETS = [
    (r'丢失|遗失|弄丢|丢了|不见了|挂失', r'失物|遗失|招领|认领|捡|拾|丢|补办|挂失|保卫处|找回'),
    (r'开门吗|开放吗|开不开|几点关门|开馆吗|是否开馆|营业吗', r'开门|开馆|开放|营业|闭馆|关门|闭店|闭门|休馆|歇业|停止接待|暂停接待|对外关闭|点钟|\d[:：]\d'),
    (r'多少钱|便宜|价格|怎么收费|收费标准|票价', r'元|价格|收费|费用|免费|补贴|折扣|优惠|减免|售价|开支'),
    (r'几点|什么时[候间]|何时|[哪几][天月日号]', r'[0-9零一二三四五六七八九十两半]+(?:个工作)?[时点日号年月周天晚]|'
      r'[:：]\d\d|前|后|次日|隔天|周[末一二三四五六日]|星期|当天|随时|全天|早晚|上午|下午|晚上|中午'),
    (r'几张|几份|几套|几本|几封|几枚|多少份|多少张', r'[0-9零一二三四五六七八九十两百]+[张份套本封枚]|不限|按需|无需|不用'),
    (r'报修|哪里维修|如何维修|找谁修', r'修|维护|故障|工单|服务热线|服务中心|更换|电话|联系'),
    (r'寒假|暑假|春假|秋假', r'寒假|暑假|春假|秋假|假期|放假|休假|留校|离校'),
]


def _relevant(query, passage):
    # Low-scoring passages about the same place must also address the
    # requested rule. The name of a place alone is not enough for permission.
    action = re.search(r'(?:允许|准许|禁止|准不准)([\u3400-\u9fff]{2,8}?)(?:[吗么呢]|$)', query)
    if action and not any(c in passage for c in action[1] if c not in '的在去把用我做'):
        return False
    return all(not re.search(request, query) or re.search(response, passage)
               for request, response in _FACETS)
