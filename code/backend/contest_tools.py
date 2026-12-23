"""Function calling for the read-only contest assistant.

The model only chooses named capabilities. Their inputs (library, query, dates,
site) are bound by the server. Only numeric outcomes return to the planner.
"""
import json
import re

from fastapi import HTTPException
import httpx

import deepseek_provider as provider

TOOLS = {
    'notices': '在当前资料中找比赛通知、报名和交件截止时间。',
    'certificates': '只读查阅获奖记录或证书，例如英语四级。',
    'official': '按学校域名和公开主题搜索官网最新公告。仅需要线上信息时调用。',
    'eligibility': '根据通知和个人证据核对资格、推荐比赛。缺资料时列出未知条件。',
    'schedule': '查询当前库日程，预览准备空档。不能保存或更改日程。',
}
SYSTEM = ('你是竞赛工具调度员。按用户目标选择必要的只读函数。可以一次调用多个，'
          '先查用户要求的来源，再核资格和空档。只能使用给定函数，参数一律为 {}。'
          '不重复调用。已满足请求时回答“完成”。不要写分析、结论或材料内容。')


def _definition(name):
    return {'type': 'function', 'function': {
        'name': name, 'description': TOOLS[name],
        'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False}}}


def parse(message, available):
    if not isinstance(message, dict) or message.get('role') != 'assistant':
        raise ValueError('missing assistant turn')
    calls = message.get('tool_calls') or []
    if not isinstance(calls, list) or len(calls) > len(available):
        raise ValueError('invalid call count')
    selected, seen = [], set()
    for call in calls:
        if not isinstance(call, dict) or call.get('type') != 'function':
            raise ValueError('unknown transport')
        spec, identifier = call.get('function'), call.get('id')
        if not isinstance(spec, dict) or not isinstance(identifier, str) or not re.fullmatch(
                r'[\w.:/-]{1,128}', identifier, re.ASCII):
            raise ValueError('invalid call')
        name, arguments = spec.get('name'), spec.get('arguments')
        if (not isinstance(name, str) or name not in available or name in seen or identifier in seen
                or not isinstance(arguments, str) or len(arguments) > 40 or json.loads(arguments) != {}):
            raise ValueError('invalid function or arguments')
        seen.update((identifier, name))
        selected.append({'type': 'function', 'id': identifier, 'function': {'name': name, 'arguments': '{}'}})
    return selected


def choose(history, available):
    """No SDK retries. A failed round falls back to a transparent local plan."""
    key, model = provider.credentials()
    payload = {'model': model, 'messages': history, 'tools': [_definition(n) for n in TOOLS if n in available],
               'tool_choice': 'auto', 'max_tokens': 280, 'thinking': {'type': 'disabled'}, 'stream': False}
    try:
        with provider.service_client(httpx.Timeout(24, connect=6)) as transport:
            response = transport.post(provider.URL, json=payload, headers={'Authorization': f'Bearer {key}'})
        provider.check_status(response)
        return parse(response.json()['choices'][0]['message'], available)
    except (httpx.HTTPError, ValueError, IndexError, KeyError, TypeError, RecursionError):
        raise HTTPException(502, '工具选择未完成。') from None


def plan(run):
    if not run.model_allowed or not run.allowed:
        return
    question = run.body.question
    if run.allowed == {'official'}:
        question = run.public_query()
    messages = [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': question}]
    for step in range(2):
        left = run.allowed.difference(run.executed)
        if not left or (step and not set(run.plan).difference(run.executed)):
            break
        yield {'type': 'step', 'tool': 'plan', 'state': 'running', 'origin': 'model'}
        with run.read():
            pass
        try:
            calls = choose(messages, left)
        except HTTPException as error:
            run.model_note = ('尚未配置模型，已用本地核对。' if error.status_code == 503 else
                              '模型调度中断，已用本地核对。')
            yield {'type': 'step', 'tool': 'plan', 'state': 'fallback', 'origin': 'local'}
            return
        if not calls:
            run.model_note = '模型未选择更多操作，已用本地核对补齐。'
            yield {'type': 'step', 'tool': 'plan', 'state': 'fallback', 'origin': 'local'}
            return
        yield {'type': 'step', 'tool': 'plan', 'state': 'done', 'origin': 'model', 'count': len(calls)}
        run.mode = 'model'
        # Always run reads before derived operations, irrespective of proposal order.
        by_name = {item['function']['name']: item for item in calls}
        for name in TOOLS:
            if name in by_name:
                yield from run.execute(name, 'model')
        messages.append({'role': 'assistant', 'content': '', 'tool_calls': calls})
        for item in calls:
            name = item['function']['name']
            messages.append({'role': 'tool', 'tool_call_id': item['id'],
                             'content': json.dumps({'count': run.executed[name]})})
