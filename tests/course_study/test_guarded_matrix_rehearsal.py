"""Offline integration of the archived source gate, A/B/C runner and Bailian meter.

Set TRADINGAGENTS_REHEARSAL_CAPTURE to the local 002130 market capture. This
integration intentionally does not bundle historical market-provider data in Git.
"""

import json
import os
import socket
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from experiments.course_study.runners.ab_matrix_runner import rehearse_abc
from experiments.course_study.runners.experiment_model_meter import (
    ModelMeterStop,
    RateCeiling,
    metered_model_request,
)
from experiments.course_study.runners.rehearsal_budget import RehearsalBudget
from experiments.course_study.runners.run_experiment_matrix import (
    market_preflight_projection,
    project_market_capture,
)
from tests.test_insight_protocol import proposal
from tests.v9_fixtures import Session
from tradingagents.execution.insight_model import InsightModelCaller
from tradingagents.execution.models import AnalysisRequest
from tradingagents.execution.native_runner import NativeRunner
from tradingagents.experiments.course_profile import COURSE_MODEL
from tradingagents.llm_clients.decisions_client import DECISIONS_ENDPOINT
from tradingagents.runtime.insight_artifacts import read_insight_publication
from tradingagents.runtime.research_checkpoint import ResearchJournal, load_checkpoint
from tradingagents.runtime.store import RunStore

MODEL = 'deepseek-v4.1-flash-1017'
RATE = RateCeiling(1000, 100, 20, 100)  # Synthetic fixture; not a real cap or tariff.


@pytest.mark.parametrize('scenario', ['resume', 'unknown_charge', 'stale_market'])
def test_archived_market_to_guarded_matrix(tmp_path, monkeypatch, scenario):
    capture_path = os.environ.get('TRADINGAGENTS_REHEARSAL_CAPTURE')
    if not capture_path:
        pytest.skip('local source capture not configured')
    raw = Path(capture_path).read_bytes()
    capture = json.loads(raw)
    root = tmp_path / 'batch'
    root.mkdir()
    budget_path = root / 'offline-model-budget.sqlite'
    limits = {'total_fen': 100, 'per_run_fen': 40}
    binding = {'batch_binding': 'guarded-fixture', **limits}
    budget_created = False
    dispatches, screens, source_loads, interrupted = [], [], [], []

    def reject_network(*_args, **_kwargs):
        pytest.fail('the guarded rehearsal must never contact external services')

    monkeypatch.setattr(socket.socket, 'connect', reject_network)
    monkeypatch.setattr(socket.socket, 'connect_ex', reject_network)
    monkeypatch.setattr(requests.Session, 'request', reject_network)
    monkeypatch.delenv('TRADINGAGENTS_LLM_BACKEND_URL', raising=False)
    monkeypatch.setenv('OPENROUTER_API_KEY', 'fixture-no-real-key')

    def fake_decisions_post(url, *, json, **_kwargs):
        assert url == DECISIONS_ENDPOINT and json['model'] == COURSE_MODEL
        assert json['provider'] == {'data_collection': 'deny'}
        assert {'evidence_sufficient', 'reasoning_sound'} <= json['questions'].keys()
        screens.append(json)
        return SimpleNamespace(status_code=200, json=lambda: {
            'id': 'offline-decision', 'model': 'perplexity/pplx-decider-flash-v1.3-20261112',
            'provider': 'Perplexity', 'usage': {'input_tokens': 20, 'output_tokens': 2, 'cost': 0},
            # Insufficient support sends C to Challenge even with a valid model snapshot.
            'answers': {key: {'type': 'noul', 'noul': 0.01} for key in json['questions']},
        })

    monkeypatch.setattr(requests, 'post', fake_decisions_post)

    if scenario == 'stale_market':
        for row in capture['draft']['capabilities']:
            if row['capability'] == 'price_history':
                row['detail']['actual_end'] = '2026-11-24'
        raw = json.dumps(capture).encode()

    def meter_rows():
        with closing(sqlite3.connect(budget_path)) as db:
            return db.execute('SELECT run,call,max_fen,actual_fen FROM calls ORDER BY rowid').fetchall()

    class CapturedSources:
        def __init__(self, _request, run_id, *_):
            self.run_id = run_id

        def collect(self):
            source_loads.append(self.run_id)
            draft, archived_record = project_market_capture(capture)  # Validate original run and source hashes first.
            source = capture['draft']
            draft, record = project_market_capture({**capture, 'draft': {
                **source, 'run_id': self.run_id,
                'evidence': [{**item, 'run_id': self.run_id} for item in source['evidence']],
            }})
            assert record.run_id != archived_record.run_id
            self.source_admission = draft.capabilities
            report = market_preflight_projection(draft, record)
            if not report['market_inputs_present']:
                raise ValueError('unqualified market input: ' + ', '.join(report['blockers']))
            return record, capture['context']

    class OfflineCaller(InsightModelCaller):
        def __call__(self, stage, context, *, phase='main'):
            self.mock_context = context
            try:
                return super().__call__(stage, context, phase=phase)
            finally:
                del self.mock_context

        def metered(self, run_id, logical, invoke, **kw):
            nonlocal budget_created
            context = self.mock_context
            budget = RehearsalBudget(budget_path, **binding, create=not budget_created)
            budget_created = True

            def mock_transport(_prompt):
                assert (run_id, logical, 3, None) in meter_rows()
                dispatches.append((run_id, logical))
                stage = logical.split('.')[1]
                if stage == 'challenge':
                    payload = {'reviews': [{'target': item['ref'], 'concern': None,
                                            'reasoning': '未见反证。', 'evidence_refs': []}
                                           for item in context['insights']]}
                elif stage == 'synthesis':
                    payload = {'judgement': '仅用于验证编排。', 'stance': 'neutral',
                               'insight_refs': ['I1'], 'reasoning': '依据已保存观点。',
                               'limitations': '非正式报告。', 'next_check': '留意后续披露。'}
                elif stage == 'operating_quality':
                    ref = context['evidence'][0]['ref']
                    payload = {'insights': [proposal(claim='已保存证据仅供流程演练。',
                                                     evidence_refs=[ref], reasoning=f'引用测试 [{ref}]。')]}
                elif stage in {'market_context', 'event_context'}:
                    payload = {'insights': []}
                else:
                    pytest.fail(f'unexpected fixture stage {stage}')
                usage = {} if scenario == 'unknown_charge' else {'input_tokens': 100, 'output_tokens': 30}
                return SimpleNamespace(content=json.dumps(payload), usage_metadata=usage)

            def mock_client(**opts):
                assert opts['max_retries'] == 0
                return SimpleNamespace(get_llm=lambda: SimpleNamespace(invoke=mock_transport))

            return metered_model_request(budget, {MODEL: RATE}, run_id, logical, invoke,
                                         **{**kw, 'client_factory': mock_client})

    req = AnalysisRequest('002130.SZ', '2026-11-25', effective_config={
        'llm_provider': 'bailian', 'quick_think_llm': MODEL, 'deep_think_llm': MODEL,
        'llm_max_tokens': 100, 'llm_max_retries': 0, 'evidence_search_enabled': False,
        'jev_model': 'offline-jev', 'jev_fallback_model': None,
    })

    def make_runner(observer):
        task = observer.store.read_snapshot(observer.run_id).metadata['ab_rehearsal_task']

        def make_caller(**kw):
            caller = OfflineCaller(**kw)
            caller.request_meter = caller.metered
            return caller

        freeze = task.endswith('/freeze')
        return NativeRunner(observer, sources_factory=CapturedSources if freeze else reject_network,
                            search_session_factory=Session if freeze else reject_network, caller_factory=make_caller)

    def run(*, rates=None):
        return rehearse_abc(root, {(req.ticker, 1): req}, make_runner=make_runner, course_jev_study=True, rehearsal_inputs={
            'capture_sha256': sha256(raw).hexdigest(), 'limits': limits, 'rates': rates or asdict(RATE),
        })

    def registry():
        return [json.loads(line) for line in (root / 'run_registry.jsonl').read_text().splitlines()]

    if scenario == 'stale_market':
        with pytest.raises(ValueError, match='price_history.complete_through_cutoff'):
            run()
        assert len(source_loads) == 1 and not dispatches and not budget_path.exists()
        assert registry()[-1]['status'] == 'failed'
        return
    if scenario == 'unknown_charge':
        with pytest.raises(ModelMeterStop, match='reservation retained'):
            run()
        assert len(dispatches) == 1 and meter_rows() == [(*dispatches[0], 3, None)]
        assert registry()[-1]['status'] == 'failed'
        with pytest.raises(ValueError, match='refusing automatic retry'):
            run()
        assert len(dispatches) == 1
        return

    original_put = ResearchJournal.put

    def after_screen(journal, key, value):
        original_put(journal, key, value)
        if key == 'insight.jev_verifications' and value and not interrupted:
            interrupted.append(journal.state['run_id'])
            raise KeyboardInterrupt

    monkeypatch.setattr(ResearchJournal, 'put', after_screen)
    with pytest.raises(KeyboardInterrupt):
        run()
    before = list(dispatches)
    assert len(interrupted) == len(screens) == 1
    checkpoint = load_checkpoint(RunStore(root / 'runs'), interrupted[0])
    decision = next(iter(checkpoint['insight.jev_verifications']))
    assert checkpoint['insight.jev_verifications'][decision]['gate_reason'] == 'insufficient_support'
    assert checkpoint[f'insight.jev_verify.{decision}']['meta']['usage']['cost'] == 0
    saved = registry()
    assert saved[-1]['status'] == 'interrupted' and saved[-1]['task'].endswith('/C')
    completed = run()
    by_kind = {task.rsplit('/', 1)[-1]: row for task, row in completed.items()}
    assert set(by_kind) == {'freeze', 'A', 'B', 'C'}
    assert source_loads == [by_kind['freeze']['run_id']]
    assert by_kind['C']['run_id'] == interrupted[0] and len(screens) == 1
    assert len({row['initial_sha256'] for row in by_kind.values()}) == 1
    assert [k for _, k in dispatches[len(before):]] == ['insight.challenge.main', 'insight.synthesis.main']
    assert not [k for k, count in Counter(dispatches).items() if count != 1]
    assert [(r, k, 3, 1) for r, k in dispatches] == meter_rows()
    store = RunStore(root / 'runs')
    for kind in 'ABC':
        report = read_insight_publication(store, by_kind[kind]['run_id'])
        assert report.stages['jev_verify'] == ('completed' if kind == 'C' else 'skipped')
        assert report.stages['challenge'] == ('skipped' if kind == 'A' else 'completed')
    assert run() == completed and len(dispatches) == len(before) + 2
    with pytest.raises(ValueError, match='batch identities changed'):
        run(rates={**asdict(RATE), 'input_micro_cny_per_token': 21})
