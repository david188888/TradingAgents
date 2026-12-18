"""Bailian model-dispatch guard. No live transport or default rate is supplied here."""

import os
from dataclasses import dataclass

_BAILIAN_BEIJING = 'https://dashscope.aliyuncs.com/compatible-mode/v1'


class ModelMeterStop(RuntimeError):
    """Stop the batch; do not convert a monetary error into a retryable model error."""


@dataclass(frozen=True)
class RateCeiling:
    input_token_limit: int
    output_token_limit: int
    input_micro_cny_per_token: int
    output_micro_cny_per_token: int

    def __post_init__(self):
        if any(type(n) is not int or n <= 0 for n in (
            self.input_token_limit, self.output_token_limit,
            self.input_micro_cny_per_token, self.output_micro_cny_per_token,
        )):
            raise ValueError('positive integer token and price ceilings are required')

    def fen(self, input_tokens, output_tokens):
        micro = input_tokens * self.input_micro_cny_per_token + output_tokens * self.output_micro_cny_per_token
        return (micro + 9_999) // 10_000


def metered_model_request(budget, rates, run_id, logical_call_id, invoke, **request):
    """Wrap the existing invoke_model_request dispatch and usage callbacks.

    Use a batch-specific ledger and provider-confirmed ceilings. No discount or
    cache credit is assumed; each charge rounds upward. A held reservation after
    dispatch blocks a restarted batch as well as the current process.
    """
    config, model = request['config'], request['model']
    rate = rates.get(model)
    cap, retries = config.get('llm_max_tokens'), config.get('llm_max_retries')
    if (rate is None or config.get('llm_provider') != 'bailian'
            or config.get('backend_url') not in (None, _BAILIAN_BEIJING)
            or os.getenv('TRADINGAGENTS_LLM_BACKEND_URL')
            or type(retries) is not int or retries != 0
            or type(cap) is not int or not 0 < cap <= rate.output_token_limit):
        raise ModelMeterStop('unpriced model, endpoint, or token/retry limit')

    original_dispatch, original_usage = request['dispatch'], request['on_usage']
    dispatched = False
    receipts = []

    def dispatch():
        nonlocal dispatched
        if dispatched:
            raise ModelMeterStop('repeated provider dispatch')
        try:
            budget.reserve(run_id, logical_call_id, rate.fen(rate.input_token_limit, cap), require_settled=True)
        except ValueError as exc:
            raise ModelMeterStop(str(exc)) from exc
        dispatched = True
        original_dispatch()

    def on_usage(usage):
        receipts.append(dict(usage))
        original_usage(usage)

    try:
        result = invoke(**{**request, 'dispatch': dispatch, 'on_usage': on_usage})
        if not dispatched:
            raise ModelMeterStop('provider result without the guarded dispatch boundary')
        return result
    finally:
        if dispatched:
            receipt = receipts[0] if len(receipts) == 1 else {}
            ti, to = receipt.get('input_tokens'), receipt.get('output_tokens')
            if type(ti) is not int or type(to) is not int or not (0 < ti <= rate.input_token_limit and 0 <= to <= cap):
                raise ModelMeterStop('unknown or out-of-bound charge; reservation retained')
            budget.settle(run_id, logical_call_id, rate.fen(ti, to))
