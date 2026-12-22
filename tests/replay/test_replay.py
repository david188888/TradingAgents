"""Frozen-input product replay, exercised offline with a fake model caller."""

import json
import socket
from hashlib import sha256

import pytest
import requests

from experiments.replay import replay
from tests.test_insight_protocol import proposal
from tests.v9_fixtures import Session, Sources
from tradingagents.execution.budget import BudgetBucket
from tradingagents.execution.models import AnalysisRequest
from tradingagents.execution.native_runner import NativeRunner
from tradingagents.observability.observer import DurableRunObserver
from tradingagents.runtime.research_checkpoint import ResearchCheckpointConflict, load_checkpoint
from tradingagents.runtime.run_models import RunSnapshot
from tradingagents.runtime.store import RunStore

VARIANTS = {'baseline': {}, 'no_challenge': {'challenge_enabled': False}}


def _call(calls):
    def call(stage, context, *, phase):
        calls.append(stage)
        if stage == 'operating_quality':
            return {'insights': [proposal(evidence_refs=[context['evidence'][0]['ref']])]}
        if stage == 'challenge':
            return {'reviews': [{'target': i['ref'], 'concern': None, 'reasoning': '无反证。', 'evidence_refs': []}
                                for i in context['insights']]}
        if stage == 'synthesis':
            return {'judgement': '现有证据支持有边界的判断。', 'stance': None, 'insight_refs': ['I1'],
                    'reasoning': '依据专项观点。', 'limitations': '部分材料缺失。', 'next_check': '关注披露。'}
        pytest.fail(f'unexpected offline stage: {stage}')
    return call


def _metered(calls, usage):
    """Meter like InsightModelCaller; stages absent from ``usage`` report no token counters."""
    def factory(*, ledger, **_):
        inner = _call(calls)

        def call(stage, context, *, phase):
            token = ledger.reserve(BudgetBucket.MAIN_ANALYSIS, stage='native.' + stage,
                                   logical_call_id=f'insight.{stage}.{phase}')
            ledger.mark_dispatched(token)
            result = inner(stage, context, phase=phase)
            ledger.settle(token, ok=True, usage_available=stage in usage, **usage.get(stage, {}))
            return result
        return call
    return factory


@pytest.fixture
def parent(tmp_path, monkeypatch):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'offline-placeholder')
    monkeypatch.setenv('TAVILY_API_KEY', 'offline-placeholder')
    config = {'llm_provider': 'deepseek', 'quick_think_llm': 'offline', 'deep_think_llm': 'offline',
              'evidence_search_enabled': False, 'stop_after_initial_insights': True,
              'evidence_source_vendors': {'identity': ['sina'], 'financial': ['sina'], 'events': [], 'calendar': [],
                                          'price': [], 'valuation': [], 'forecasts': [], 'peers': []}}
    request = AnalysisRequest('002130.SZ', '2026-10-28', effective_config=config)
    store = RunStore(tmp_path / 'parent')
    snapshot = RunSnapshot.create(ticker=request.ticker, analysis_date=request.analysis_date)
    store.create_run(snapshot)
    observer = DurableRunObserver(store, snapshot.run_id, development_assertions=False)
    calls = []
    NativeRunner(observer, sources_factory=Sources, search_session_factory=Session,
                 caller_factory=lambda **_: _call(calls)).run(request)

    def forbidden(*_args, **_kwargs):
        pytest.fail('replay must not contact a network transport')

    monkeypatch.setattr(requests.Session, 'request', forbidden)
    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    return store.root, snapshot.run_id


def _hashes(root):
    return {p.relative_to(root): sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}


def _variants(tmp_path, value=VARIANTS):
    path = tmp_path / 'variants.json'
    path.write_text(json.dumps(value))
    return path


def test_dry_run_plans_without_calls_or_writes(tmp_path, parent, capsys):
    store, run_id = parent
    out = tmp_path / 'replay'
    calls = []
    assert replay.main(['--parent-store', str(store), '--parent-run', run_id, '--variants', str(_variants(tmp_path)),
                        '--out', str(out)], caller_factory=lambda **_: _call(calls)) is None
    printed = capsys.readouterr().out
    plan = json.loads(printed[:printed.rindex('}') + 1])
    assert calls == [] and not out.exists()
    by_name = {row['variant']: row for row in plan['children']}
    assert by_name['baseline']['stages']['challenge_response'] == [1, 2]
    assert by_name['no_challenge']['stages']['challenge_response'] == [0, 0]
    assert by_name['no_challenge']['total'] == [1, 2]
    assert plan['logical_model_calls'] == [3, 7] and plan['execute'] is False


def test_execute_writes_children_and_leaves_parent_unchanged(tmp_path, parent):
    store, run_id = parent
    before = _hashes(store)
    out = tmp_path / 'replay'
    calls = []
    summary = replay.main(['--parent-store', str(store), '--parent-run', run_id, '--variants', str(_variants(tmp_path)),
                           '--out', str(out), '--execute'],
                          caller_factory=_metered(calls, {'synthesis': {'input_tokens': 100, 'output_tokens': 10}}))
    assert _hashes(store) == before
    assert calls == ['challenge', 'synthesis', 'synthesis']
    children = {child['variant']: child for child in summary['children']}
    assert {child['status'] for child in children.values()} == {'completed'}
    for name, overlay in VARIANTS.items():
        child = children[name]
        state = load_checkpoint(RunStore(out / 'runs'), child['run_id'])
        lineage = state['experiment_lineage']
        assert (lineage['parent_run_id'], lineage['condition'], lineage['overlay']) == (run_id, name, overlay)
        assert state['identity']['config']['stop_after_initial_insights'] is False
        assert child['accepted_insights'] == 1 and child['cited_insights'] == 1 and child['stance'] == 'unrated'
        assert set(child['l0']) >= {'future_leakage', 'invalid_citations', 'unmatched_numbers'}
    assert 'challenge_enabled' not in load_checkpoint(RunStore(out / 'runs'), children['baseline']['run_id'])[
        'identity']['config']
    assert load_checkpoint(RunStore(out / 'runs'), children['no_challenge']['run_id'])[
        'identity']['config']['challenge_enabled'] is False
    # Challenge reported no token counters: they stay unknown, never zero, and the total is partial.
    usage = children['baseline']['usage']
    assert usage['research_total']['calls'] == 2
    assert usage['research_total']['input_tokens'] == {'value': 100, 'known_attempts': 1}
    challenge, = [row for row in usage['stages'] if row['stage_id'] == 'challenge_response']
    assert challenge['input_tokens'] == {'value': None, 'known_attempts': 0}
    saved = json.loads((out / 'replay_summary.json').read_text())
    assert [c['variant'] for c in saved['children']] == ['baseline', 'no_challenge']
    table = (out / 'replay_summary.md').read_text()
    assert '| baseline | 1 | completed | 2 | ≥100 (1/2 known) | ≥10 (1/2 known) |' in table
    assert '| baseline | 1 | challenge_response | 1 | unknown | unknown | unknown |' in table
    assert '| no_challenge | 1 | completed | 1 | 100 | 10 |' in table
    registry = json.loads((out / 'pack_registry.json').read_text())
    assert [(r['condition'], r['seed'], r['ticker']) for r in registry['reports']] == [
        ('baseline', 1, '002130.SZ'), ('no_challenge', 1, '002130.SZ')]


def test_failed_child_is_recorded_and_others_continue(tmp_path, parent):
    store, run_id = parent

    def failing(**_):
        def call(stage, context, *, phase):
            raise RuntimeError('provider unavailable')
        return call

    summary = replay.main(['--parent-store', str(store), '--parent-run', run_id, '--variants',
                           str(_variants(tmp_path)), '--out', str(tmp_path / 'replay'), '--execute'],
                          caller_factory=failing)
    assert [(c['status'], c['error_type']) for c in summary['children']] == [('failed', 'RuntimeError')] * 2


def test_rejects_upstream_overlays_product_stores_and_unfrozen_parents(tmp_path, parent, monkeypatch):
    store, run_id = parent
    with pytest.raises(ValueError, match='overlay field'):
        replay.plan(store, run_id, {'v4': {'insight_experiment': 'compact'}})
    with pytest.raises(ValueError, match='overlay field'):
        replay.plan(store, run_id, {'freeze': {'stop_after_initial_insights': True}})
    with pytest.raises(ValueError, match='requires challenge_enabled'):
        replay.plan(store, run_id, {'bad': {'challenge_enabled': False, 'jev_verification_enabled': True}})
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    with pytest.raises(ValueError, match='outside'):
        replay._out_store(tmp_path / 'home' / '.tradingagents' / 'web' / 'replay', store)
    with pytest.raises(ValueError, match='separate'):
        replay._out_store(store / 'child', store)
    # --out may already hold the variants file in use, but nothing else and nothing named like an output.
    out = tmp_path / 'replay'
    out.mkdir()
    variants = _variants(out)
    assert replay._out_store(out, store, variants) == out.resolve()
    with pytest.raises(ValueError, match='new, empty'):
        replay._out_store(out, store)
    (out / 'old.txt').write_text('earlier result')
    with pytest.raises(ValueError, match='new, empty'):
        replay._out_store(out, store, variants)
    clash = tmp_path / 'clash'
    clash.mkdir()
    (clash / 'replay_summary.json').write_text('{}')
    with pytest.raises(ValueError, match='new, empty'):
        replay._out_store(clash, store, clash / 'replay_summary.json')
    with pytest.raises(SystemExit):
        replay.main(['--parent-store', str(store), '--parent-run', run_id, '--variants', str(variants),
                     '--out', str(tmp_path / 'new'), '--supplements', 'cached'])
    # An ordinary product run saves no initial-insight freeze; here, a run with no checkpoint at all.
    other = RunStore(tmp_path / 'other')
    snapshot = RunSnapshot.create(ticker='002130.SZ', analysis_date='2026-10-28')
    other.create_run(snapshot)
    with pytest.raises(ResearchCheckpointConflict, match='initial-insight freeze'):
        replay.plan(other.root, snapshot.run_id, {'baseline': {}})
