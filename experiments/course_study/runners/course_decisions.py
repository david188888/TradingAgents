"""Single-dispatch Decisions client for the guarded course experiment."""
import math
import re
from decimal import Decimal

import httpx

from experiments.course_study.runners.experiment_model_meter import ModelMeterStop
from tradingagents.experiments.course_profile import COURSE_MODEL
from tradingagents.llm_clients.decisions_client import DECISIONS_ENDPOINT, JevVerificationError

_METADATA_FIELDS = ('id', 'model', 'provider')


def _unique_object(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError('duplicate Decisions JSON key')
        data[key] = value
    return data


def _receipt_identity(data, api_key):
    identity = dict.fromkeys(_METADATA_FIELDS)
    for field in identity:
        value = data.get(field)
        chars = r'A-Za-z0-9_.:/+ -' if field == 'provider' else r'A-Za-z0-9_.:/+-'
        if (isinstance(value, str) and api_key not in value
                and re.fullmatch(rf'[{chars}]{{1,256}}', value)):
            identity[field] = value
    return identity


def _receipt_cost(cost):
    if type(cost) is int and cost >= 0:
        return cost
    if isinstance(cost, Decimal) and cost.is_finite() and cost >= 0:
        if cost == 0:
            return 0
        number = float(cost)
        return number if math.isfinite(number) and number > 0 else str(cost)
    return None


def guarded_course_decision(*, model, insight_state, questions, timeout, retries,
                            api_key, client, before_send, save_receipt):
    """Persist the dispatch boundary and receipt before allowing any score through.

    Receipt fields: ``http_status``, ``cost``, ``id``, ``model``, ``provider``.
    Only HTTP 200 with cost equal to numeric zero can settle a reservation.
    """
    if model != COURSE_MODEL or type(retries) is not int or retries != 1:
        raise ModelMeterStop('Decisions must use the course model and a single attempt')
    if not isinstance(api_key, str) or not api_key.strip():
        raise ModelMeterStop('missing explicit Decisions API credential')

    def persist(status, cost=None, data=None):
        try:
            save_receipt({'http_status': status, 'cost': cost,
                          **_receipt_identity(data or {}, api_key)})
        except ModelMeterStop:
            raise
        except Exception:
            raise ModelMeterStop('could not persist Decisions receipt; reservation retained') from None

    before_send()
    try:
        response = client.post(
            DECISIONS_ENDPOINT, follow_redirects=False, timeout=timeout,
            headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
            json={'model': model, 'state': insight_state, 'questions': questions,
                  'provider': {'data_collection': 'deny'}},
        )
    except httpx.HTTPError:
        persist(None)
        raise ModelMeterStop('Decisions transport outcome unknown; reservation retained') from None

    try:
        data = response.json(parse_float=Decimal, object_pairs_hook=_unique_object)
    except (ValueError, ArithmeticError, RecursionError):
        data = None
    data = data if isinstance(data, dict) else {}
    usage = data.get('usage')
    cost = _receipt_cost(usage.get('cost')) if isinstance(usage, dict) else None
    persist(response.status_code, cost, data)
    if response.status_code != 200 or cost != 0:
        raise ModelMeterStop('Decisions did not confirm an HTTP 200 zero charge; reservation retained')

    answers = data.get('answers')
    if not isinstance(answers, dict) or not questions.keys() <= answers.keys():
        raise JevVerificationError('Invalid or incomplete Decisions answers')
    scores = {}
    for name in questions:
        answer = answers[name]
        prob = answer.get('noul') if isinstance(answer, dict) and answer.get('type') == 'noul' else None
        if type(prob) not in (int, Decimal) or not 0 <= prob <= 1:
            raise JevVerificationError('Invalid Decisions probability')
        scores[name] = float(prob)

    for field in ('input_tokens', 'output_tokens'):
        value = usage.get(field)
        if value is not None and (type(value) is not int or value < 0):
            raise JevVerificationError('Invalid Decisions usage')
    meta = {}
    for field in _METADATA_FIELDS:
        value = data.get(field)
        if value is not None and not isinstance(value, str):
            raise JevVerificationError('Invalid Decisions metadata')
        meta[field] = value or ''
    meta['usage'] = {key: value for key, value in usage.items() if type(value) is int}
    for key, value in usage.items():
        if isinstance(value, Decimal) and math.isfinite(number := float(value)):
            meta['usage'][key] = number
    return scores, meta
