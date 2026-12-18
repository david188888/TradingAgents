"""Single-attempt course Bailian wire; no default credential or SDK routing."""

import hashlib
import json
from types import SimpleNamespace

import httpx

from experiments.course_study.runners.experiment_model_meter import ModelMeterStop, RateCeiling
from tradingagents.execution.model_support import unique_object

MODEL = 'deepseek-v4.1-flash-1017'
ENDPOINT = 'https://dashscope.aliyuncs.com/compatible-mode/v1'
URL = ENDPOINT + '/chat/completions'
# Beijing list price at the more expensive time of day, without cache discounts.
# Provider limit and +10 output tolerance: archived 2026-11-30 fee verification.
RATE = RateCeiling(1_048_576, 24_576 + 10, 2, 8)
OUTPUT_MARGIN = 10
OUTPUT_CAPS = {'operating_quality': 24576, 'event_context': 16384, 'market_context': 16384,
               'challenge': 16384, 'response': 16384, 'synthesis': 12288, 'repair': 4096}
MAX_BODY_BYTES = 8 * 1024 * 1024


def _usage(data, cap, rate=RATE):
    usage = data.get('usage') if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        return None
    input_tokens, output_tokens = usage.get('prompt_tokens'), usage.get('completion_tokens')
    if (type(input_tokens) is not int or type(output_tokens) is not int
            or not 0 < input_tokens <= rate.input_token_limit or not 0 <= output_tokens <= cap + OUTPUT_MARGIN
            or ('total_tokens' in usage and (type(usage['total_tokens']) is not int
                                             or usage['total_tokens'] != input_tokens + output_tokens))):
        return None
    details = usage.get('completion_tokens_details')
    reasoning = details.get('reasoning_tokens') if isinstance(details, dict) else None
    if reasoning is not None and (type(reasoning) is not int or not 0 <= reasoning <= output_tokens):
        return None
    return {'input_tokens': input_tokens, 'output_tokens': output_tokens,
            **({'output_token_details': {'reasoning': reasoning}} if reasoning is not None else {})}


def guarded_bailian_request(audit, api_key, client, run_id, logical, invoke, *,
                            approved_model=MODEL, rate=RATE, on_response=None, transport_timeout=120, **request):
    cfg = request['config']
    _, stage, phase = logical.split('.')
    group = 'repair' if phase == 'repair' else 'response' if stage.startswith('response_') else stage
    cap = OUTPUT_CAPS.get(group)
    if (logical != f'insight.{stage}.{phase}' or phase not in {'main', 'repair'} or cap is None
            or request['model'] != approved_model or cfg.get('llm_provider') != 'bailian'
            or cfg.get('backend_url') != ENDPOINT or cfg.get('llm_max_tokens') != cap
            or type(cfg.get('llm_max_retries')) is not int or cfg['llm_max_retries'] != 0
            or request['response_format'] != {'type': 'json_object'}):
        raise ModelMeterStop('unapproved Bailian request policy')

    def factory(*, provider, model, base_url, max_retries, max_tokens, timeout, response_format, **kwargs):
        if (provider, model, base_url, max_retries, max_tokens, response_format) != (
            'bailian', approved_model, ENDPOINT, 0, cap, {'type': 'json_object'}
        ) or kwargs not in ({}, {'enable_thinking': False}):
            raise ModelMeterStop('unexpected Bailian client configuration')

        def complete(prompt):
            messages = [{'role': 'user', 'content': prompt}] if isinstance(prompt, str) else prompt
            body = {'model': approved_model, 'messages': messages, 'max_completion_tokens': cap,
                    'response_format': response_format, 'stream': False}
            if kwargs:
                body['enable_thinking'] = False
            encoded = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
            if not encoded or len(encoded) > MAX_BODY_BYTES or api_key.encode() in encoded:
                raise ModelMeterStop('unapproved Bailian request body')
            remaining = min(timeout, request['ensure_active'](), transport_timeout)
            if cap + OUTPUT_MARGIN > rate.output_token_limit:
                raise ModelMeterStop('unapproved Bailian output ceiling')
            audit.begin(run_id, logical, reserve_fen=rate.fen(rate.input_token_limit, cap + OUTPUT_MARGIN),
                        route='bailian', request_sha256=hashlib.sha256(encoded).hexdigest())
            request['dispatch']()
            status, raw = None, bytearray()
            try:
                with client.stream('POST', URL, content=encoded,
                    headers={'Authorization': 'Bearer ' + api_key, 'Content-Type': 'application/json'},
                    timeout=remaining, follow_redirects=False) as response:
                    status = response.status_code
                    for chunk in response.iter_bytes():
                        if len(raw) + len(chunk) > MAX_BODY_BYTES:
                            raise ModelMeterStop('oversized Bailian response')
                        raw.extend(chunk)
                data = json.loads(raw, object_pairs_hook=unique_object)
            except (httpx.HTTPError, ValueError, ModelMeterStop) as exc:
                audit.finish(run_id, logical, receipt={'http_status': status, 'error_type': type(exc).__name__,
                             'response_sha256': hashlib.sha256(raw).hexdigest()}, actual_fen=None)
                raise ModelMeterStop('Bailian charge unknown; reservation retained') from None
            usage = _usage(data, cap, rate) if status == 200 else None
            receipt = {'http_status': status, 'response_sha256': hashlib.sha256(raw).hexdigest(), 'usage': usage}
            charge = rate.fen(usage['input_tokens'], usage['output_tokens']) if usage is not None else None
            audit.finish(run_id, logical, receipt=receipt, actual_fen=charge)
            if usage is None:
                raise ModelMeterStop('Bailian charge unknown; reservation retained')
            choices = data.get('choices')
            if (data.get('model') != approved_model or not isinstance(choices, list) or len(choices) != 1
                    or not isinstance(choices[0], dict) or api_key.encode() in raw):
                raise ModelMeterStop('Bailian completion does not match the locked model')
            choice = choices[0]
            message = choice.get('message')
            if (choice.get('finish_reason') not in {'length', 'stop'} or not isinstance(message, dict)
                    or not isinstance(message.get('content'), str)):
                raise ModelMeterStop('Bailian completion is not a bounded text response')
            if on_response is not None:
                on_response(run_id, logical, message['content'], choice['finish_reason'])
            return SimpleNamespace(content=message['content'], usage_metadata=usage,
                                   response_metadata={'finish_reason': choice['finish_reason']})

        return SimpleNamespace(get_llm=lambda: SimpleNamespace(invoke=complete))

    def on_error(category, exc):
        if isinstance(exc, ModelMeterStop):
            raise exc
        request['on_error'](category, exc)

    return invoke(**{**request, 'client_factory': factory, 'dispatch': lambda: None, 'on_error': on_error})
