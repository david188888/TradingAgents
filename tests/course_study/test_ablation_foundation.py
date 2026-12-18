"""Offline A/B/C comparisons share an immutable, committed upstream frontier."""

from dataclasses import replace
from hashlib import sha256

import pytest

from tests.test_insight_protocol import proposal
from tests.v9_fixtures import setup
from tradingagents.execution.config_identity import SemanticConfigError
from tradingagents.execution.native_runner import NativeResumeGuard, NativeRunner, native_identity
from tradingagents.experiments.fork import load_frozen_fork
from tradingagents.observability.observer import DurableRunObserver
from tradingagents.runtime.reports import ReportArtifactWriter
from tradingagents.runtime.research_checkpoint import ResearchCheckpointConflict, load_checkpoint
from tradingagents.runtime.run_models import RunSnapshot
from tradingagents.runtime.store import RunStore


def test_disabled_challenge_rejects_jev_and_non_boolean(tmp_path, monkeypatch):
    _, request, *_ = setup(tmp_path, monkeypatch, enabled=False)
    explicit_default = replace(request, effective_config={**request.effective_config, 'challenge_enabled': True})
    assert native_identity(request) == native_identity(explicit_default)
    for new, message in (
        ({'challenge_enabled': False, 'jev_verification_enabled': True}, 'requires challenge_enabled'),
        ({'challenge_enabled': 1}, 'challenge_enabled must be boolean'),
        ({'stop_after_initial_insights': 'false'}, 'stop_after_initial_insights must be boolean'),
    ):
        with pytest.raises(SemanticConfigError, match=message):
            native_identity(replace(request, effective_config={**request.effective_config, **new}))


def test_native_forks_have_exactly_one_upstream_and_publish(tmp_path, monkeypatch):
    runner, request, parent, parent_run_id, *_ = setup(tmp_path / 'upstream', monkeypatch, enabled=False)
    base = {**request.effective_config, 'insight_review_policy': 'targeted-v1'}
    stages = []

    class Caller:
        def __call__(self, stage, context, *, phase):
            stages.append(stage)
            if stage in {'operating_quality', 'event_context', 'market_context'}:
                return {'insights': [proposal(evidence_refs=[context['evidence'][0]['ref']])]}
            if stage == 'challenge':
                return {'reviews': [{'target': i['ref'], 'concern': None, 'reasoning': '无额外反证。',
                                     'evidence_refs': []} for i in context['insights']]}
            if stage == 'synthesis':
                assert context['insights']
                assert bool(context['reviewed_targets']) == (condition != 'A')
                return {'judgement': '现有证据支持有边界的判断。', 'stance': 'neutral', 'insight_refs': ['I1'],
                        'reasoning': '依据专项观点。', 'limitations': '部分材料缺失。', 'next_check': '关注披露。'}
            raise AssertionError(stage)

        def call_jev_verification(self, insight_id, state, questions):
            stages.append('jev_verify')
            scores = {key: 0.0 for key in questions if key.startswith('conflict_')}
            # Below the product bypass threshold, so C still reaches Challenge.
            scores.update({'evidence_sufficient': 0.5, 'reasoning_sound': 0.5})
            return scores, {'model': 'offline-jev'}

    runner.caller_factory = lambda **_: Caller()
    freeze_request = replace(request, effective_config={**base, 'stop_after_initial_insights': True})
    initial = runner.run(freeze_request)
    parent_state = load_checkpoint(parent, parent_run_id)
    assert 'native_publication_candidate' not in parent_state
    assert 'challenge' not in stages and 'synthesis' not in stages
    assert initial.insights and initial.merged.evidence
    assert runner.run(freeze_request, checkpoint_guard=NativeResumeGuard()) == initial

    def parent_hashes():
        return {p.name: sha256(p.read_bytes()).hexdigest() for p in (parent.root / parent_run_id).rglob('*') if p.is_file()}

    hashes = parent_hashes()
    results = set()
    for condition in ('A', 'B', 'C'):
        config = {**base, 'challenge_enabled': condition != 'A', 'jev_verification_enabled': condition == 'C'}
        child_request = replace(request, effective_config=config)
        store = RunStore(tmp_path / 'forks')
        child = RunSnapshot.create(ticker=request.ticker, analysis_date=request.analysis_date)
        store.create_run(child)
        observer = DurableRunObserver(store, child.run_id, development_assertions=False)

        def forbidden(*args, **kwargs):
            pytest.fail('fork must not initialize upstream dependencies')

        executor = NativeRunner(observer, caller_factory=lambda **_: Caller(), sources_factory=forbidden,
                                search_session_factory=forbidden)
        fork = load_frozen_fork(parent, parent_run_id, condition=condition, seed=1)
        stages.clear()

        def authorize(journal):
            journal.put('publication_authorized', True)

        result = executor.run(child_request, frozen_fork=fork, publication_authorizer=authorize)
        report = result.final_state['native_research_record']
        assert report['synthesis'] is not None
        assert 'unreviewed_insights' not in report['gaps']
        assert report['stages']['challenge'] == ('completed' if condition != 'A' else 'skipped')
        assert report['stages']['jev_verify'] == ('completed' if condition == 'C' else 'skipped')
        assert all(value == 'skipped' for key, value in report['stages'].items() if key.startswith('response_'))
        assert 'challenge' in stages if condition != 'A' else 'challenge' not in stages
        assert 'jev_verify' in stages if condition == 'C' else 'jev_verify' not in stages
        saved = load_checkpoint(store, child.run_id)
        assert saved['insight.review_catalog'] == parent_state['insight.review_catalog']
        assert saved['insight.initial_frozen'] == parent_state['insight.initial_frozen']
        assert 'native_seed' not in saved and 'insight.batch.operating_quality' not in saved
        results.add(saved['experiment_lineage']['initial_sha256'])
        publication = ReportArtifactWriter(store).publish_final(child.run_id, result.final_state, request.ticker)
        assert publication.complete_report.is_file()
        stages.clear()
        assert executor.run(child_request, frozen_fork=fork, publication_authorizer=authorize,
                            checkpoint_guard=NativeResumeGuard()).final_state == result.final_state
        assert stages == []
        with pytest.raises(ResearchCheckpointConflict, match='lineage changed'):
            executor.run(child_request, frozen_fork=replace(fork, seed=2), publication_authorizer=authorize,
                         checkpoint_guard=NativeResumeGuard())

    assert len(results) == 1
    assert parent_hashes() == hashes
