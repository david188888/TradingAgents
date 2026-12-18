import json
import os
import re
import socket
from collections import Counter
from pathlib import Path

import httpx
import pytest

from experiments.course_study.runners import course_batch as batch
from experiments.course_study.runners.course_bailian import MODEL, URL
from experiments.course_study.runners.course_batch import (
    CODE_ROOT,
    OFFER_URL,
    CourseAudit,
    approved_pairs,
    prepare_manifest,
    run_batch,
    sha,
    verify_free_offer,
)
from experiments.course_study.runners.experiment_model_meter import ModelMeterStop
from tests.test_insight_protocol import proposal
from tradingagents.experiments.course_profile import COURSE_MODEL
from tradingagents.experiments.fork import load_frozen_fork
from tradingagents.llm_clients.decisions_client import DECISIONS_ENDPOINT
from tradingagents.runtime.research_checkpoint import ResearchJournal, load_checkpoint
from tradingagents.runtime.store import RunStore


@pytest.fixture
def setup(tmp_path, monkeypatch):
    capture = os.getenv('TRADINGAGENTS_COURSE_CAPTURE')
    if not capture:
        pytest.skip('local held-out source archives not configured (not published in Git)')
    archive = Path(capture)
    draft = json.loads((CODE_ROOT / 'experiments/course_study/manifest.draft.json').read_bytes())
    manifest = prepare_manifest(draft, archive, '2026-12-01')
    def deny(*_args, **_kwargs):
        pytest.fail('course batch test must not open a network socket')
    monkeypatch.setattr(socket.socket, 'connect', deny)
    monkeypatch.setattr(socket.socket, 'connect_ex', deny)
    root = tmp_path / 'batch'
    approval = {'approved_by': 'David Liu', 'approval_id': 'offline-test-wave', 'manifest_sha256': sha(manifest),
                'run_root': str(root), 'pairs': [['002371.SZ', 1]], 'max_total_fen': 800, 'max_per_run_fen': 800,
                'decisions_route_verified_free': True}
    return archive, manifest, root, approval


def _fixture(stage, context):
    if stage == 'synthesis':
        return {'judgement': '仅供断网编排验证。', 'stance': 'neutral', 'insight_refs': ['I1'],
                'reasoning': '依据已保存观点。', 'limitations': '非正式报告。', 'next_check': '留意后续披露。'}
    if stage == 'challenge':
        return {'reviews': [{'target': item['ref'], 'concern': None, 'reasoning': '未见反证。', 'evidence_refs': []}
                            for item in context['insights']]}
    if stage == 'operating_quality':
        ref = context['evidence'][0]['ref']
        return {'insights': [proposal(claim='已保存证据仅供流程验证。', evidence_refs=[ref],
                                     reasoning=f'引用测试 [{ref}]。')]}
    assert stage in {'market_context', 'event_context'}
    return {'insights': []}


def _mock(request, landed, root, scenario):
    assert request.method == 'POST'
    body = json.loads(request.content)
    assert len(list((root / 'receipts').glob('*.start.json'))) == len(landed) + 1
    assert len(list((root / 'receipts').glob('*.receipt.json'))) == len(landed)
    if str(request.url) == DECISIONS_ENDPOINT:
        assert body['model'] == COURSE_MODEL and request.headers['Authorization'] == 'Bearer mock-router-fixture'
        landed.append('decisions')
        return httpx.Response(200, json={'id': 'fixture-decision', 'model': 'perplexity/pplx-decider-flash-v1.3-20261112',
            'provider': 'Perplexity', 'usage': {'input_tokens': 4, 'output_tokens': 1, 'cost': 0},
            'answers': {key: {'type': 'noul', 'noul': 0.01} for key in body['questions']}})
    assert str(request.url) == URL and request.headers['Authorization'] == 'Bearer mock-bailian-fixture'
    assert body['stream'] is False and body['max_completion_tokens'] > 0
    text = body['messages'][1]['content'][1]['text']
    stage = re.match(r'Role: ([a-z_]+)\.', text).group(1)
    is_repair = body['max_completion_tokens'] == 4096
    assert (body.get('enable_thinking') is False) == is_repair
    landed.append(stage + '.repair' if is_repair else stage)
    catalog = json.loads(body['messages'][1]['content'][0]['text'].split('(DATA):\n', 1)[1])
    dynamic = json.loads(text.split('Stage context:\n', 1)[1])
    if stage in ('operating_quality', 'market_context', 'event_context'):
        assert dynamic['search_requests_allowed'] is False and 'capability_catalog' not in dynamic
    if scenario == 'timeout':
        raise httpx.ReadTimeout('simulated paid response is unknown')
    if scenario == 'redirect':
        return httpx.Response(307, headers={'Location': 'https://example.com/'}, json={})
    if scenario in {'reply_repair', 'reply_repair_timeout'} and stage == 'challenge':
        value = {'reviews': [{'target': item['ref'], 'concern': '仍需核验。', 'reasoning': '存在替代解释。',
                              'evidence_refs': []} for item in dynamic['insights']]}
    elif scenario in {'reply_repair', 'reply_repair_timeout'} and stage == 'response_operating_quality':
        assert dynamic['assigned'] == ['I1']
        if is_repair:
            assert dynamic['issues'] == [{'target': 'I1', 'code': 'reference_unknown'}]
            assert 'Repair only the listed assigned targets' in text
            if scenario == 'reply_repair_timeout':
                raise httpx.ReadTimeout('simulated repair cost unknown')
        else:
            assert 'Repair only the listed assigned targets' not in text and 'issues' not in dynamic
        value = {'responses': [{'target': 'I1', 'action': 'maintain', 'reasoning': '保留原先判断。',
                                'evidence_refs': [catalog['evidence'][0]['ref']] if is_repair else ['E99999'],
                                'replacement': None}]}
    else:
        value = _fixture(stage, {**catalog, **dynamic})
    choice = {'finish_reason': 'stop', 'message': {'content': json.dumps(value)}}
    usage = {} if scenario == 'missing_usage' else {'prompt_tokens': 100, 'completion_tokens': 20,
                                                    'total_tokens': 120, 'completion_tokens_details': {'reasoning_tokens': 10}}
    return httpx.Response(200, json={'model': MODEL, 'choices': [choice], 'usage': usage})


def _run(setup, landed, scenario='ok', **kwargs):
    archive, manifest, root, approval = setup
    def at(url):
        def dispatch(request):
            assert str(request.url) == url
            return _mock(request, landed, root, scenario)
        return httpx.Client(transport=httpx.MockTransport(dispatch))

    with at(URL) as bailian, at(DECISIONS_ENDPOINT) as router:
        return run_batch(root, manifest, approval, archive, bailian_key='mock-bailian-fixture',
                         decisions_key='mock-router-fixture', bailian_http=bailian, router_http=router, **kwargs)


def test_first_pair_closed_evidence_no_replay_after_saved_decision(setup, monkeypatch):
    root = setup[2]
    landed, interrupted = [], []
    put = ResearchJournal.put

    def interrupt(journal, key, value):
        put(journal, key, value)
        if key == 'insight.jev_verifications' and value and not interrupted:
            interrupted.append(journal.state['run_id'])
            raise KeyboardInterrupt

    monkeypatch.setattr(ResearchJournal, 'put', interrupt)
    with pytest.raises(KeyboardInterrupt):
        _run(setup, landed)
    assert landed.count('decisions') == 1
    complete = _run(setup, landed)
    expected = Counter({'operating_quality': 1, 'market_context': 1, 'event_context': 1,
                        'market_context.repair': 1, 'event_context.repair': 1,
                        'synthesis': 3, 'challenge': 2, 'decisions': 1})
    assert Counter(landed) == expected
    assert len(complete) == 4 and len({row['initial_sha256'] for row in complete.values()}) == 1
    assert _run(setup, landed) == complete and Counter(landed) == expected
    store = RunStore(root / 'runs')
    for run in complete.values():
        state = load_checkpoint(store, run['run_id'])
        assert state['identity']['course_archived_evidence_only'] is True
        assert state['identity']['capability_supplement_policy'] is None
    for path in (root / 'receipts').glob('*.json'):
        assert 'mock-bailian-fixture' not in path.read_text() and 'mock-router-fixture' not in path.read_text()
    # Retaining the receipts while losing the database cannot permit a fresh budget.
    (root / 'budget.sqlite').rename(root / 'preserved.sqlite')
    with pytest.raises(ModelMeterStop, match='ledger unavailable'):
        _run(setup, landed)
    assert Counter(landed) == expected


def test_reply_repair_is_identically_audited_in_b_and_c(setup):
    landed = []
    completed = _run(setup, landed, scenario='reply_repair')
    assert landed.count('response_operating_quality') == landed.count('response_operating_quality.repair') == 2
    for arm in ('B', 'C'):
        finished = completed[f'002371.SZ/s1/{arm}']
        assert finished['stages']['response_operating_quality'] == 'completed'
        receipt = setup[2] / 'receipts' / (finished['run_id'] + '--insight.response_operating_quality.repair.receipt.json')
        assert json.loads(receipt.read_bytes())['actual_fen'] > 0


def test_recovery_runs_only_b_from_external_freeze_without_decisions(setup, monkeypatch):
    archive, manifest, source, prior_approval = setup
    completed = _run(setup, [])
    parent = completed['002371.SZ/s1/freeze']
    fork = load_frozen_fork(RunStore(source / 'runs'), parent['run_id'], condition='B', seed=1)
    registry_before = (source / 'run_registry.jsonl').read_bytes()
    root = source.parent / 'recovery'
    recovery = {'run_root': str(root), 'previous_reference_fen': 91, 'max_attempt_fen': 400}
    monkeypatch.setattr(batch, 'first_b_recovery', lambda _archive: (recovery, fork))
    manifest = {**manifest, 'decisions': None, 'b_recovery': recovery}
    approval = {**prior_approval, 'approval_id': 'offline-b-recovery', 'run_root': str(root),
                'manifest_sha256': sha(manifest), 'decisions_route_verified_free': False,
                'max_per_run_fen': 400, 'max_total_fen': 400}
    with pytest.raises(ValueError, match='isolated B recovery'):
        approved_pairs(manifest, {**approval, 'pairs': [['002371.SZ', 2]]}, root)
    calls = []
    with httpx.Client(transport=httpx.MockTransport(lambda req: _mock(req, calls, root, 'reply_repair'))) as bailian:
        options = {'bailian_key': 'mock-bailian-fixture', 'bailian_http': bailian,
                   'decisions_key': None, 'router_http': None}
        rows = run_batch(root, manifest, approval, archive, **options)
        assert run_batch(root, manifest, approval, archive, **options) == rows
    assert list(rows) == ['002371.SZ/s1/B']
    assert rows['002371.SZ/s1/B']['parent_run_id'] == parent['run_id']
    assert rows['002371.SZ/s1/B']['initial_sha256'] == parent['initial_sha256']
    assert calls == ['challenge', 'response_operating_quality', 'response_operating_quality.repair', 'synthesis']
    assert (source / 'run_registry.jsonl').read_bytes() == registry_before


def test_reply_repair_unknown_charge_stops_before_any_more_dispatch(setup):
    landed = []
    with pytest.raises(ModelMeterStop, match='reservation retained'):
        _run(setup, landed, scenario='reply_repair_timeout')
    assert landed[-2:] == ['response_operating_quality', 'response_operating_quality.repair']
    assert landed.count('response_operating_quality.repair') == 1 and 'decisions' not in landed
    with pytest.raises(ModelMeterStop, match='unresolved charge'):
        _run(setup, landed, scenario='reply_repair_timeout')
    assert landed.count('response_operating_quality.repair') == 1


@pytest.mark.parametrize('scenario', ['timeout', 'redirect', 'missing_usage'])
def test_unknown_money_stops_batch_and_reopening(setup, scenario):
    landed = []
    with pytest.raises(ModelMeterStop, match='reservation retained'):
        _run(setup, landed, scenario)
    assert len(landed) == 1
    with pytest.raises(ModelMeterStop, match='unresolved charge'):
        _run(setup, landed)
    assert len(landed) == 1
    statuses = [json.loads(line)['status'] for line in (setup[2] / 'run_registry.jsonl').read_text().splitlines()]
    assert statuses[-1] == 'failed' and 'completed' not in statuses


def test_interrupted_after_settlement_cannot_resend_or_mark_complete(setup, monkeypatch):
    landed = []
    finish = CourseAudit.finish

    def interrupted(*args, **kwargs):
        finish(*args, **kwargs)
        raise KeyboardInterrupt

    monkeypatch.setattr(CourseAudit, 'finish', interrupted)
    with pytest.raises(KeyboardInterrupt):
        _run(setup, landed)
    assert len(landed) == 1
    monkeypatch.setattr(CourseAudit, 'finish', finish)
    with pytest.raises(ModelMeterStop, match='response_unknown'):
        _run(setup, landed)
    assert len(landed) == 1
    statuses = [json.loads(line)['status'] for line in (setup[2] / 'run_registry.jsonl').read_text().splitlines()]
    assert statuses[-2:] == ['running', 'failed'] and 'completed' not in statuses


def test_confirmation_scope_and_budget_are_mandatory(setup):
    _, manifest, root, approval = setup
    for invalid in ({'manifest_sha256': 'wrong'}, {'run_root': str(root.parent)}, {'max_per_run_fen': 801},
                    {'max_total_fen': 12001}, {'pairs': [['300750.SZ', 1]]}, {'decisions_route_verified_free': False}):
        with pytest.raises(ValueError):
            approved_pairs(manifest, {**approval, **invalid}, root)
    assert approved_pairs(manifest, approval, root) == [['002371.SZ', 1]]


@pytest.mark.parametrize('pricing', [{'prompt': '0', 'completion': '0'}, {'prompt': '0', 'completion': '1'}, {}])
def test_free_offer_needs_a_unique_zero_tariff(pricing):
    manifest = {'decisions': {'gate': {'profiles': [{'provider': 'Perplexity'}]}}}

    def get(request):
        assert request.method == 'GET' and str(request.url) == OFFER_URL and 'Authorization' not in request.headers
        return httpx.Response(200, json={'data': {'id': COURSE_MODEL,
            'endpoints': [{'provider_name': 'Perplexity', 'pricing': pricing}]}})

    with httpx.Client(transport=httpx.MockTransport(get)) as client:
        if pricing.get('completion') == '0':
            verify_free_offer(client, manifest)
        else:
            with pytest.raises(ModelMeterStop, match='no dispatch'):
                verify_free_offer(client, manifest)


@pytest.mark.parametrize('setting', [None, 'http://example.net:1234', 'http://localhost',
                                     'http://user:password@127.0.0.1:1234', 'socks5://127.0.0.1:1234',
                                     'http://127.0.0.1:1234/other', 'http://localhost:1234?debug=1'])
def test_proxy_must_be_local_explicit_and_have_no_credentials(setting):
    with pytest.raises(batch.OfferCheckError, match='no dispatch'):
        batch.loopback_https_proxy({'https': setting})


def test_openrouter_client_uses_local_proxy_only_for_approved_routes(monkeypatch):
    constructed, forwarded = [], []

    def fake_transport(**options):
        constructed.append(options)

        def respond(request):
            forwarded.append((options.get('proxy'), request.method, str(request.url)))
            assert request.headers.get('Proxy-Authorization') is None
            return httpx.Response(200)

        return httpx.MockTransport(respond)

    monkeypatch.setattr(batch.httpx, 'HTTPTransport', fake_transport)
    monkeypatch.setattr(batch, 'getproxies_environment', lambda: {'https': 'http://localhost:12345'})
    with batch.openrouter_client() as router:
        assert router.get(OFFER_URL).status_code == 200
        assert router.post(DECISIONS_ENDPOINT).status_code == 200
        for method, url in (('POST', URL), ('GET', DECISIONS_ENDPOINT), ('GET', OFFER_URL + '?x=1')):
            with pytest.raises(httpx.UnsupportedProtocol):
                router.request(method, url)
    proxy = 'http://127.0.0.1:12345'
    assert constructed == [{'trust_env': False, 'verify': True, 'retries': 0, 'proxy': proxy}]
    assert forwarded == [(proxy, 'GET', OFFER_URL), (proxy, 'POST', DECISIONS_ENDPOINT)]


def test_budget_boundary_refuses_first_provider_send(setup):
    archive, manifest, root, approval = setup
    landed = []
    with pytest.raises(ModelMeterStop, match='budget exceeded'):
        _run((archive, manifest, root, {**approval, 'max_per_run_fen': 1}), landed)
    assert not landed
