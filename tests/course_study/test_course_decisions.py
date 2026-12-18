import json

import httpx
import pytest

from experiments.course_study.runners.course_decisions import guarded_course_decision
from experiments.course_study.runners.experiment_model_meter import ModelMeterStop
from tradingagents.experiments.course_profile import COURSE_MODEL, course_study_gate
from tradingagents.llm_clients.decisions_client import DECISIONS_ENDPOINT, JevVerificationError
from tradingagents.research.jev_gate import evaluate

QUESTIONS = {'evidence_sufficient': {'type': 'noul'}, 'reasoning_sound': {'type': 'noul'}}
STATE = {'private': 'original insight text'}
KEY = 'mock-key-not-for-receipts'
SNAPSHOT = 'perplexity/pplx-decider-flash-v1.3-20261112'


def _payload():
    return {'id': 'dec-offline', 'model': SNAPSHOT, 'provider': 'Perplexity',
            'usage': {'cost': 0.0, 'input_tokens': 17, 'output_tokens': 3},
            'answers': {name: {'type': 'noul', 'noul': 0.9} for name in QUESTIONS}}


@pytest.fixture
def mock_call():
    events, receipts = [], []

    def invoke(response, **overrides):
        def handler(request):
            assert events == ['dispatch']
            events.append('transport')
            assert str(request.url) == DECISIONS_ENDPOINT
            assert request.method == 'POST'
            assert request.headers['authorization'] == f'Bearer {KEY}'
            assert request.extensions['timeout']['read'] == 4
            assert json.loads(request.content) == {
                'model': COURSE_MODEL, 'state': STATE, 'questions': QUESTIONS,
                'provider': {'data_collection': 'deny'},
            }
            if isinstance(response, Exception):
                raise response
            return response

        def save_receipt(receipt):
            assert events == ['dispatch', 'transport']
            events.append('receipt')
            receipts.append(receipt)

        # Upstream supplies a disabled client; enable it here to check that the
        # request itself independently disables redirect following.
        with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
            return guarded_course_decision(**{
                'model': COURSE_MODEL, 'insight_state': STATE, 'questions': QUESTIONS,
                'timeout': 4, 'retries': 1, 'api_key': KEY, 'client': client,
                'before_send': lambda: events.append('dispatch'), 'save_receipt': save_receipt,
                **overrides,
            })

    return invoke, events, receipts


@pytest.mark.parametrize('model,provider,expected', [
    (SNAPSHOT, 'Perplexity', 'jev_clear'),
    ('perplexity/unapproved', 'Perplexity', 'jev_uncertain'),
    (SNAPSHOT, 'Other Provider', 'jev_uncertain'),
])
def test_zero_receipt_preserves_returned_identity_for_locked_gate(mock_call, model, provider, expected):
    invoke, events, receipts = mock_call
    payload = {**_payload(), 'model': model, 'provider': provider, 'raw': STATE, 'secret': KEY}
    scores, meta = invoke(httpx.Response(200, json=payload))
    assert events == ['dispatch', 'transport', 'receipt']
    assert receipts == [{'http_status': 200, 'cost': 0, 'id': 'dec-offline',
                         'model': model, 'provider': provider}]
    assert scores == dict.fromkeys(QUESTIONS, 0.9)
    assert meta == {field: payload[field] for field in ('id', 'model', 'provider', 'usage')}
    gate = course_study_gate('insight-handoff-v3', {
        'jev_model': COURSE_MODEL, 'jev_fallback_model': None, 'jev_candidate_limit': 126,
        'jev_verification_enabled': True,
    })
    assert evaluate(gate, meta, scores, QUESTIONS, cited_covered=True)[0] == expected


@pytest.mark.parametrize('overrides', [
    {'model': 'other'}, {'retries': 2}, {'retries': True}, {'api_key': None},
])
def test_invalid_configuration_does_not_dispatch(mock_call, overrides):
    invoke, events, receipts = mock_call
    with pytest.raises(ModelMeterStop):
        invoke(httpx.Response(200), **overrides)
    assert events == receipts == []


@pytest.mark.parametrize('status,content,cost', [
    (200, b'not valid JSON', None),
    (200, b'{"usage":{}}', None),
    (200, b'{"usage":{"cost":"0"}}', None),
    (200, b'{"usage":{"cost":false}}', None),
    (200, b'{"usage":{"cost":NaN}}', None),
    (200, b'{"usage":{"cost":1,"cost":0}}', None),
    (200, b'{"usage":{"cost":0.01}}', 0.01),
    (200, b'{"usage":{"cost":1e-500}}', '1E-500'),
    (200, b'{"usage":{"cost":-1e-500}}', None),
    (307, b'{"usage":{"cost":0}}', 0),
    (429, b'{}', None),
    (500, b'{}', None),
])
def test_unconfirmed_zero_never_retries_or_follows_redirect(mock_call, status, content, cost):
    invoke, events, receipts = mock_call
    with pytest.raises(ModelMeterStop, match='reservation retained'):
        invoke(httpx.Response(status, content=content, headers={'location': 'https://invalid.local/'}))
    assert events == ['dispatch', 'transport', 'receipt']
    assert receipts == [{'http_status': status, 'cost': cost, 'id': None, 'model': None, 'provider': None}]


def test_unknown_transport_never_retries_and_records_no_raw_error(mock_call):
    invoke, events, receipts = mock_call
    with pytest.raises(ModelMeterStop, match='transport outcome unknown') as error:
        invoke(httpx.ReadTimeout(KEY))
    assert KEY not in str(error.value)
    assert events == ['dispatch', 'transport', 'receipt']
    assert receipts == [{'http_status': None, 'cost': None, 'id': None, 'model': None, 'provider': None}]


@pytest.mark.parametrize('answer', [None, {'type': 'refusal'}, {'type': 'noul', 'noul': True}])
def test_zero_cost_is_saved_even_for_nonstandard_answers(mock_call, answer):
    invoke, events, receipts = mock_call
    payload = _payload()
    payload['answers']['reasoning_sound'] = answer
    payload['id'] = KEY
    payload['model'] = STATE['private']
    with pytest.raises(JevVerificationError):
        invoke(httpx.Response(200, json=payload))
    assert events == ['dispatch', 'transport', 'receipt']
    assert receipts[0]['cost'] == 0
    assert receipts[0]['id'] is None
    assert receipts[0]['model'] is None


def test_dispatch_boundary_failure_prevents_transport(mock_call):
    invoke, events, receipts = mock_call

    def fail():
        raise ModelMeterStop('reservation failed')

    with pytest.raises(ModelMeterStop, match='reservation failed'):
        invoke(httpx.Response(200, json=_payload()), before_send=fail)
    assert events == receipts == []


def test_receipt_write_failure_prevents_scoring(mock_call):
    invoke, events, receipts = mock_call

    def fail(_receipt):
        raise OSError('fixture failure')

    with pytest.raises(ModelMeterStop, match='could not persist'):
        invoke(httpx.Response(200, json=_payload()), save_receipt=fail)
    assert events == ['dispatch', 'transport']
    assert not receipts
