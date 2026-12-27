"""Evidence-boundary replay: specialists rerun on the parent's saved evidence; supplements off or cached only."""

import json
import socket
from datetime import date

import pytest
import requests

from experiments.replay import replay
from tests.replay.test_replay import _hashes, _variants
from tests.test_insight_protocol import proposal
from tests.v9_fixtures import Session, Sources
from tradingagents.execution import capability_gateway
from tradingagents.execution.models import AnalysisRequest
from tradingagents.execution.native_runner import NativeRunner
from tradingagents.execution.search_coordinator import SearchCoordinator
from tradingagents.observability.observer import DurableRunObserver
from tradingagents.research.native_versions import (
    EXPERIMENTAL_INSIGHT_CONTEXT_POLICY,
    INSIGHT_PROMPT_POLICY,
    REVISION_POLICY,
    SCOPED_REPAIR_POLICY,
)
from tradingagents.runtime.research_checkpoint import ResearchCheckpointConflict, load_checkpoint
from tradingagents.runtime.run_models import RunSnapshot
from tradingagents.runtime.store import RunStore

TODAY = date.today().isoformat()
ORDERS = '客户订单是否变化'
BUYBACK = {'capability_id': 'disclosure_search', 'query': 'H股 回购 进展公告', 'gap_reason': '缺少回购执行情况。'}
CAPITAL = {'capability_id': 'disclosure_search', 'query': '增资扩股 进展公告', 'gap_reason': '缺少增资条款。'}
HOLDERS = {'capability_id': 'holder_change', 'query': '', 'gap_reason': '缺少增减持记录。'}
ROWS = {'H股 回购 进展公告': '关于H股回购股份方案的进展公告', '增资扩股 进展公告': '关于控股子公司增资扩股暨关联交易的进展公告'}


def _caller(calls, requests_by_role):
    def call(stage, context, *, phase):
        calls.append((stage, phase))
        if stage in {'operating_quality', 'event_context', 'market_context'}:
            reply = {'insights': [proposal(evidence_refs=[context['evidence'][0]['ref']])]}
            return {**reply, **requests_by_role.get(stage, {})} if phase == 'main' else reply
        if stage == 'challenge':
            return {'reviews': [{'target': i['ref'], 'concern': None, 'reasoning': '无反证。', 'evidence_refs': []}
                                for i in context['insights']]}
        if stage == 'synthesis':
            return {'judgement': '现有证据支持有边界的判断。', 'stance': None, 'insight_refs': ['I1'],
                    'reasoning': '依据专项观点。', 'limitations': '部分材料缺失。', 'next_check': '关注披露。'}
        pytest.fail(f'unexpected offline stage: {stage}')
    return call


def _rows(request, **_):
    return [{'published': TODAY, 'title': ROWS[request.query], 'url': '', 'announcement_id': request.query,
             'kind': '公告', 'source_name': 'cninfo.announcements'}]


PARENT_REQUESTS = {'operating_quality': {'search_requests': [ORDERS]},
                   'event_context': {'capability_requests': [BUYBACK, CAPITAL]}}


@pytest.fixture
def parent(tmp_path, monkeypatch):
    """A completed product run that searched one question and executed two disclosure queries in one batch."""
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'offline-placeholder')
    monkeypatch.setenv('TAVILY_API_KEY', 'offline-placeholder')
    monkeypatch.delenv('TAVILY_API_KEYS', raising=False)
    monkeypatch.setattr(capability_gateway, '_fetch', _rows)
    config = {'llm_provider': 'deepseek', 'quick_think_llm': 'offline', 'deep_think_llm': 'offline',
              'evidence_source_vendors': {'identity': ['sina'], 'financial': ['sina'], 'events': [], 'calendar': [],
                                          'price': [], 'valuation': [], 'forecasts': [], 'peers': []}}
    request = AnalysisRequest('002130.SZ', TODAY, effective_config=config)
    store = RunStore(tmp_path / 'parent')
    snapshot = RunSnapshot.create(ticker=request.ticker, analysis_date=request.analysis_date)
    store.create_run(snapshot)
    observer = DurableRunObserver(store, snapshot.run_id, development_assertions=False)
    calls = []
    NativeRunner(observer, sources_factory=Sources, search_session_factory=Session,
                 caller_factory=lambda **_: _caller(calls, PARENT_REQUESTS)).run(
        request, publication_authorizer=lambda journal: journal.put('publication_authorized', True))
    assert ('operating_quality', 'supplement_1') in calls

    def forbidden(*_args, **_kwargs):
        pytest.fail('evidence-boundary replay must not collect, search or fetch')

    for target, name in ((requests.Session, 'request'), (socket.socket, 'connect'), (SearchCoordinator, 'collect'),
                         (capability_gateway, '_fetch'), (Sources, 'collect')):
        monkeypatch.setattr(target, name, forbidden)
    return store.root, snapshot.run_id


def _plan(store, run_id, variants):
    return {row['variant']: row for row in replay.plan(store, run_id, variants, boundary='evidence',
                                                       supplements='cached')}


@pytest.mark.parametrize('supplements', [None, 'cached'])
def test_dry_run_plans_specialists_and_supplements_without_calls(tmp_path, parent, capsys, supplements):
    store, run_id = parent
    out, calls = tmp_path / 'replay', []
    assert replay.main(['--parent-store', str(store), '--parent-run', run_id, '--boundary', 'evidence',
                        '--variants', str(_variants(tmp_path, {'baseline': {'insight_repair_policy': None}})),
                        '--out', str(out), *(['--supplements', supplements] if supplements else [])],
                       caller_factory=lambda **_: _caller(calls, {})) is None
    printed = capsys.readouterr().out
    plan = json.loads(printed[:printed.rindex('}') + 1])
    assert calls == [] and not out.exists() and plan['boundary'] == 'evidence'
    child, = plan['children']
    roles = child['stages']['initial_research'][0]
    assert roles >= 2 and child['stages']['initial_research'] == [roles, roles]
    assert child['total'][0] <= child['total'][1] == plan['logical_model_calls'][1]
    if supplements is None:
        assert child['supplements'] == 'off' and child['cached_supplements'] is None
        assert child['stages']['supplement_review'] == [0, 0]
    else:
        assert child['supplements'] == 'cached' and child['stages']['supplement_review'][1] > 0
        assert child['cached_supplements'] == {'web_search': 1, 'capability': 2}


def test_overlays_land_in_child_identity(parent):
    store, run_id = parent
    rows = _plan(store, run_id, {'baseline': {'insight_repair_policy': None, 'insight_revision_policy': None},
                                 'v4_compact': {'insight_experiment': 'compact', 'insight_repair_policy': None},
                                 'scoped_repair': {}, 'old_prompts': {'insight_prompt_policy': None}})
    assert 'insight_repair_policy' not in rows['baseline']['identity']
    assert 'insight_revision_policy' not in rows['baseline']['identity']
    assert 'insight_prompt_policy' not in rows['old_prompts']['identity']
    assert rows['scoped_repair']['identity']['insight_prompt_policy'] == INSIGHT_PROMPT_POLICY
    assert rows['scoped_repair']['identity']['insight_revision_policy'] == REVISION_POLICY
    assert 'insight_experiment' not in rows['baseline']['identity']['config']
    v4 = rows['v4_compact']['identity']
    assert v4['insight_context_policy'] == EXPERIMENTAL_INSIGHT_CONTEXT_POLICY
    assert v4['config']['insight_experiment'] == 'compact' and 'insight_repair_policy' not in v4
    assert rows['scoped_repair']['identity']['insight_repair_policy'] == SCOPED_REPAIR_POLICY
    # v4 has one fewer supplement round.
    assert rows['v4_compact']['stages']['supplement_review'][1] < rows['baseline']['stages']['supplement_review'][1]
    with pytest.raises(ValueError, match='overlay field'):
        _plan(store, run_id, {'more_search': {'evidence_search_enabled': False}})
    with pytest.raises(ValueError, match='insight_repair_policy'):
        _plan(store, run_id, {'bad': {'insight_repair_policy': 'scoped-repair-v0'}})
    with pytest.raises(ValueError, match='insight_revision_policy'):
        _plan(store, run_id, {'bad': {'insight_revision_policy': 'retain-accepted-v0'}})


def test_execute_reruns_specialists_from_saved_evidence_and_supplements(tmp_path, parent):
    store, run_id = parent
    before = _hashes(store)
    parent_state = load_checkpoint(RunStore(store), run_id)
    out, calls = tmp_path / 'replay', []
    child_requests = {'operating_quality': {'search_requests': [ORDERS, '新问题未被父运行检索']},
                      'event_context': {'capability_requests': [BUYBACK, HOLDERS]}}
    summary = replay.main(['--parent-store', str(store), '--parent-run', run_id, '--boundary', 'evidence',
                           '--variants', str(_variants(tmp_path, {'baseline': {'insight_repair_policy': None},
                                                                  'scoped_repair': {}})),
                           '--out', str(out), '--supplements', 'cached', '--execute'],
                          caller_factory=lambda **_: _caller(calls, child_requests))
    assert _hashes(store) == before
    assert [c['status'] for c in summary['children']] == ['completed', 'completed']
    assert calls.count(('operating_quality', 'main')) == 2 and ('event_context', 'supplement_1') in calls
    child = summary['children'][0]
    served = {(item['kind'], item['role'], json.dumps(item['query'], ensure_ascii=False)): item['hit']
              for item in child['supplement_replay']}
    assert served == {('web_search', 'operating_quality', json.dumps(ORDERS, ensure_ascii=False)): True,
                      ('web_search', 'operating_quality', '"新问题未被父运行检索"'): False,
                      ('capability', 'event_context', json.dumps(BUYBACK, ensure_ascii=False)): True,
                      ('capability', 'event_context', json.dumps(HOLDERS, ensure_ascii=False)): False}
    assert {'replay_supplement_unavailable:web_search', 'replay_supplement_unavailable:holder_change'} <= set(
        child['gaps'])
    state = load_checkpoint(RunStore(out / 'runs'), child['run_id'])
    assert 'insight_repair_policy' not in state['identity']
    assert state['native_seed']['run_id'] == child['run_id']
    assert state['native_seed']['evidence'] == parent_state['native_seed']['evidence']
    # Only the buyback announcement is served: the capital-increase row belongs to the other saved query.
    parent_capability = next(value for key, value in parent_state['results'].items()
                             if key.startswith('capability.batch.'))
    buyback, capital = parent_capability['admitted']['observations']
    sources = {s['evidence_id'] for s in state['insight.review_catalog']['sources']}
    assert buyback['source']['evidence_id'] in sources and capital['source']['evidence_id'] not in sources
    parent_search = {o['source']['evidence_id'] for key, value in parent_state['results'].items()
                     if key.startswith('search.admission.') for o in value['admitted']['observations']}
    seed_ids = {source['evidence_id'] for source in parent_state['native_seed']['evidence']}
    assert parent_search and parent_search.isdisjoint(seed_ids) and parent_search <= sources
    assert [r['hit'] for r in state['results']['replay.capability.round.1']['requests']] == [True, False]
    scoped = load_checkpoint(RunStore(out / 'runs'), summary['children'][1]['run_id'])
    assert scoped['identity']['insight_repair_policy'] == SCOPED_REPAIR_POLICY
    table = (out / 'replay_summary.md').read_text()
    assert '| baseline | 1 | cached | 2 | 2 |' in table


def test_supplements_off_by_default_records_every_request_as_a_gap(tmp_path, parent):
    store, run_id = parent
    out, calls = tmp_path / 'replay', []
    summary = replay.main(['--parent-store', str(store), '--parent-run', run_id, '--boundary', 'evidence',
                           '--variants', str(_variants(tmp_path, {'baseline': {}})), '--out', str(out), '--execute'],
                          caller_factory=lambda **_: _caller(calls, PARENT_REQUESTS))
    child, = summary['children']
    assert child['status'] == 'completed' and child['supplements'] == 'off'
    # The parent's own requests would all hit the cache; with supplements off none is looked up or reviewed.
    assert [(item['kind'], item['hit']) for item in child['supplement_replay']] == [
        ('capability', False), ('capability', False), ('web_search', False)]
    assert not any(phase.startswith('supplement') for _, phase in calls)
    assert {'replay_supplement_disabled:web_search', 'replay_supplement_disabled:disclosure_search'} <= set(
        child['gaps'])
    assert not any(gap.startswith('replay_supplement_unavailable:') for gap in child['gaps'])
    snapshot = RunStore(out / 'runs').read_snapshot(child['run_id'])
    assert (snapshot.llm_provider, snapshot.quick_think_llm, snapshot.deep_think_llm) == ('deepseek', 'offline', 'offline')
    assert '| baseline | 1 | off | 0 | 3 |' in (out / 'replay_summary.md').read_text()


def test_rejects_parent_without_saved_evidence(tmp_path):
    other = RunStore(tmp_path / 'other')
    snapshot = RunSnapshot.create(ticker='002130.SZ', analysis_date='2026-10-28')
    other.create_run(snapshot)
    with pytest.raises(ResearchCheckpointConflict, match='saved product evidence record'):
        replay.plan(other.root, snapshot.run_id, {'baseline': {}}, boundary='evidence')
