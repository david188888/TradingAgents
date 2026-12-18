"""A/B scheduler and the real runner, protected by offline fixture transports."""

import json
import socket
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest
import requests

from experiments.course_study.runners.ab_matrix_runner import rehearse_ab
from tests.test_insight_protocol import proposal
from tests.v9_fixtures import Session, Sources, setup
from tradingagents.execution.native_runner import NativeRunner
from tradingagents.runtime.insight_artifacts import read_insight_publication
from tradingagents.runtime.reports import ReportArtifactWriter
from tradingagents.runtime.research_checkpoint import load_checkpoint
from tradingagents.runtime.store import RunStore


@pytest.fixture
def local_run(tmp_path, monkeypatch):
    _, request, *_ = setup(tmp_path / 'setup-fixture', monkeypatch, enabled=False)

    def forbidden(*_args, **_kwargs):
        pytest.fail('offline rehearsal must not contact a network transport')

    monkeypatch.setattr(requests.Session, 'request', forbidden)
    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    calls = []

    def runner(observer):
        run_id = observer.run_id
        task = observer.store.read_snapshot(run_id).metadata['ab_rehearsal_task']
        ticker, seed, kind = task.split('/')

        class SyntheticSources(Sources):
            def _get(self, url, **kwargs):
                content = super()._get(url, **kwargs)
                if 'CorpInfo' in url and ticker != request.ticker:
                    code, exchange = ticker.split('.')
                    content = content.replace('沃尔核材', '合成测试公司').replace('002130', code)
                    return content.replace('深圳', '上海') if exchange == 'SH' else content
                return content

        def call(stage, context, *, phase):
            calls.append((task, stage))
            if stage == 'operating_quality':
                return {'insights': [proposal(evidence_refs=[context['evidence'][0]['ref']],
                                              limitations=f'仅为离线样本（{seed}），尚缺后续订单。')]}
            if stage == 'challenge':
                return {'reviews': [{'target': i['ref'], 'concern': None, 'reasoning': '无反证。',
                                     'evidence_refs': []} for i in context['insights']]}
            if stage == 'synthesis':
                judgement = {'A': '现有证据支持有边界的判断。', 'B': '暂时不能排除经营波动。',
                             'C': '当前信号很弱，仅保留观察。'}[kind]
                return {'judgement': judgement, 'stance': 'neutral', 'insight_refs': ['I1'],
                        'reasoning': '依据专项观点。', 'limitations': '部分材料缺失。', 'next_check': '关注披露。'}
            pytest.fail(f'unexpected offline stage: {stage}')

        freeze = kind == 'freeze'
        return NativeRunner(observer, sources_factory=SyntheticSources if freeze else forbidden,
                            search_session_factory=Session if freeze else forbidden, caller_factory=lambda **_: call)

    return {(request.ticker, 1): request}, runner, calls


def _registry(root):
    return [json.loads(line) for line in (root / 'run_registry.jsonl').read_text().splitlines()]


def test_rehearsal_resumes_same_id_and_never_reruns_finished_work(tmp_path, monkeypatch, local_run):
    requests_by_seed, runner, calls = local_run
    root = tmp_path / 'experiment'
    original = ReportArtifactWriter.publish_final
    blocked = []

    def interrupt_once(writer, run_id, *args):
        task = writer.store.read_snapshot(run_id).metadata['ab_rehearsal_task']
        if task.endswith('/B') and not blocked:
            blocked.append(run_id)
            raise KeyboardInterrupt  # B JSON committed, Markdown still absent.
        return original(writer, run_id, *args)

    monkeypatch.setattr(ReportArtifactWriter, 'publish_final', interrupt_once)
    with pytest.raises(KeyboardInterrupt):
        rehearse_ab(root, requests_by_seed, make_runner=runner)
    saved_calls = list(calls)
    before = _registry(root)
    assert [row['status'] for row in before if row.get('task', '').endswith('/B')] == [
        'allocated', 'running', 'interrupted',
    ]
    store = RunStore(root / 'runs')
    [parent] = [row for row in before if row.get('task', '').endswith('/freeze') and row['status'] == 'completed']
    parent_dir = store.root / parent['run_id']

    def parent_hashes():
        return {p.relative_to(parent_dir): sha256(p.read_bytes()).hexdigest()
                for p in parent_dir.rglob('*') if p.is_file()}

    hashes = parent_hashes()
    assert read_insight_publication(store, blocked[0]).synthesis is not None
    progress = []
    completed = rehearse_ab(root, requests_by_seed, make_runner=runner, progress=progress.append)
    assert [row['status'] for row in progress] == ['skipped_completed', 'skipped_completed', 'running', 'completed']
    assert calls == saved_calls
    assert len({row['initial_sha256'] for row in completed.values()}) == 1
    assert len({row['run_id'] for row in completed.values()}) == 3
    assert parent_hashes() == hashes
    store = RunStore(root / 'runs')  # A different writer invalidates in-process sequence watermarks.
    for kind in ('A', 'B'):
        row, = [row for key, row in completed.items() if key.endswith('/' + kind)]
        report = read_insight_publication(store, row['run_id'])
        assert report.stages['challenge'] == ('skipped' if kind == 'A' else 'completed')
        assert report.stages['jev_verify'] == 'skipped'
        assert row['parent_run_id'] == parent['run_id']
        assert (store.root / row['report']).is_file()
        state = load_checkpoint(store, row['run_id'])
        assert 'native_seed' not in state and state['experiment_lineage']['seed'] == 1
        if kind == 'B':
            assert row['run_id'] == blocked[0]
    assert rehearse_ab(root, requests_by_seed, make_runner=runner) == completed
    assert calls == saved_calls
    changed = {key: replace(value, analysis_date='2026-11-20') for key, value in requests_by_seed.items()}
    with pytest.raises(ValueError, match='batch identities changed'):
        rehearse_ab(root, changed, make_runner=runner)


def test_rehearsal_archives_failure_without_retry(tmp_path, local_run):
    requests_by_seed, _, calls = local_run
    root = tmp_path / 'failure'

    def broken(observer):
        calls.append(observer.run_id)
        raise RuntimeError('error detail is not copied to batch registry')

    with pytest.raises(RuntimeError):
        rehearse_ab(root, requests_by_seed, make_runner=broken)
    with pytest.raises(ValueError, match='refusing automatic retry'):
        rehearse_ab(root, requests_by_seed, make_runner=broken)
    assert len(calls) == 1
    rows = _registry(root)
    assert [row['status'] for row in rows] == ['batch', 'allocated', 'running', 'failed']
    assert rows[-1]['run_id'] == calls[0] and rows[-1]['error_type'] == 'RuntimeError'
    assert 'error detail' not in (root / 'run_registry.jsonl').read_text()


@pytest.mark.parametrize('size', [1, 16], ids=['single', 'matrix'])
def test_abc_restarts_after_saved_screen_without_rebilling(tmp_path, monkeypatch, local_run, size):
    """Native execution with synthetic data, model transport and per-call charges only."""
    from experiments.course_study.eval.l0_rules import evaluate_l0
    from experiments.course_study.eval.normalize import normalize_report
    from experiments.course_study.eval.pack_builder import build
    from experiments.course_study.eval.schemas import EvidenceBundle
    from experiments.course_study.runners.ab_matrix_runner import (
        SimulatedMeteredCaller,
        rehearse_abc,
    )
    from experiments.course_study.runners.rehearsal_budget import RehearsalBudget
    from experiments.course_study.runners.run_experiment_matrix import plan_abc
    from tradingagents.runtime.research_checkpoint import ResearchJournal

    requests_by_seed, fixture_runner, _ = local_run
    plan = None
    if size == 16:
        manifest_path = Path(__file__).resolve().parents[2] / 'experiments' / 'course_study' / 'manifest.draft.json'
        plan = plan_abc(json.loads(manifest_path.read_text(encoding='utf-8')))
        base = next(iter(requests_by_seed.values()))
        requests_by_seed = {(row['ticker'], row['seed']): replace(
            base, ticker=row['ticker'], analysis_date='2026-11-20',  # Fixture only; no formal date was set.
            effective_config={**base.effective_config, 'jev_model': 'offline-jev', 'jev_fallback_model': None})
            for row in plan['tasks'] if row['kind'] == 'freeze'}
    assert len(requests_by_seed) == size
    cut_pair = sorted(requests_by_seed)[(size - 1) // 2]
    interrupted_task = f'{cut_pair[0]}/s{cut_pair[1]}/C'
    root = tmp_path / 'batch'
    db = tmp_path / 'simulated-fen.sqlite'
    dispatched = []

    def make_runner(observer):
        runner = fixture_runner(observer)
        base_call = runner.caller_factory()
        task = observer.store.read_snapshot(observer.run_id).metadata['ab_rehearsal_task']
        ledger = RehearsalBudget(db, total_fen=100 * size, per_run_fen=40)

        class OfflineCaller:
            def __call__(self, stage, context, *, phase):
                dispatched.append((task, f'{stage}/{phase}'))
                return base_call(stage, context, phase=phase)

            def call_jev_verification(self, insight_id, state, questions):
                dispatched.append((task, f'jev/{insight_id}'))
                # Below the product bypass threshold, so the interrupted C still reaches Challenge.
                return {k: 0.0 if k.startswith('conflict_') else 0.5 for k in questions}, {'model': 'offline-jev'}

        runner.caller_factory = lambda **_: SimulatedMeteredCaller(
            OfflineCaller(), ledger, observer.run_id, reserve_fen=5, charge_fen=3)
        return runner

    original = ResearchJournal.put
    interrupted = []

    def stop_after_screen(journal, key, value):
        original(journal, key, value)
        if key == 'insight.jev_verifications' and value and not interrupted:
            run_id = journal.state['run_id']
            if any(row.get('run_id') == run_id and row.get('task') == interrupted_task for row in _registry(root)):
                interrupted.append(run_id)
                raise KeyboardInterrupt

    monkeypatch.setattr(ResearchJournal, 'put', stop_after_screen)
    with pytest.raises(KeyboardInterrupt):
        rehearse_abc(root, requests_by_seed, make_runner=make_runner)
    before = list(dispatched)
    saved = {row['task']: row for row in _registry(root) if row['status'] == 'completed'}
    assert len(saved) == 4 * ((size - 1) // 2) + 3
    assert [key.split('/')[0] for task, key in before if task == interrupted_task] == ['jev']
    history = []
    rows = rehearse_abc(root, requests_by_seed, make_runner=make_runner, progress=history.append)
    assert {row['task'] for row in history if row['status'] == 'skipped_completed'} == set(saved)
    assert all(rows[task] == row for task, row in saved.items())
    assert rows[interrupted_task]['run_id'] == interrupted[0]
    assert [row['status'] for row in history if row['task'] == interrupted_task] == ['running', 'completed']
    after = dispatched[len(before):]
    assert [key.split('/')[0] for task, key in after if task == interrupted_task] == ['challenge', 'synthesis']
    assert not set(saved) & {task for task, _ in after}
    assert len(rows) == len({row['run_id'] for row in rows.values()}) == 4 * size
    if plan:
        assert set(rows) == {row['task_id'] for row in plan['tasks']}
    for ticker, seed in requests_by_seed:
        parent = rows[f'{ticker}/s{seed}/freeze']
        assert all((rows[f'{ticker}/s{seed}/{kind}']['parent_run_id'],
                    rows[f'{ticker}/s{seed}/{kind}']['initial_sha256']) ==
                   (parent['run_id'], parent['initial_sha256']) for kind in ('A', 'B', 'C'))

    store = RunStore(root / 'runs')
    entries, l0 = [], {}
    for key, row in rows.items():
        ticker, seed, kind = key.split('/')
        if kind == 'freeze':
            continue
        report = read_insight_publication(store, row['run_id'])
        assert report.ticker == ticker and report.analysis_date.isoformat() == requests_by_seed[ticker, int(seed[1:])].analysis_date
        assert report.stages['jev_verify'] == ('completed' if kind == 'C' else 'skipped')
        assert report.stages['challenge'] == ('skipped' if kind == 'A' else 'completed')
        path = tmp_path / f'{ticker}-{seed}-{kind}.json'
        path.write_text(report.model_dump_json(), encoding='utf-8')
        entries.append({'ticker': ticker, 'seed': int(seed[1:]), 'source_type': 'tradingagents',
                        'condition': kind, 'report': str(path)})
        normalized = normalize_report('tradingagents', report, anon_id='RPT-000', company_name='合成公司')
        l0[key] = evaluate_l0(normalized, EvidenceBundle(merged=report.catalogs['review'])).model_dump(mode='json')
    packs_dir = tmp_path / 'packs'
    packs = build({'reports': entries}, packs_dir)
    assert packs == {'reports': 3 * size, 'pairs': 2 * size, 'tasks': 7 * size, 'members': 3}
    singles = list(packs_dir.glob('member_*/single/*.md'))
    pair_paths = {path.stem: path for path in packs_dir.glob('member_*/pairwise/*.md')}
    assert len(singles) == 3 * size and len(pair_paths) == 4 * size
    blind = json.loads((packs_dir / 'blind_key.json').read_text(encoding='utf-8'))
    for pair in blind['pairs']:
        fw, rev = (pair_paths[pair['task_ids'][side]] for side in ('FWD', 'REV'))
        assert fw.parents[1] != rev.parents[1]
        forward, reverse = [p.read_text(encoding='utf-8').split('## 基准证据包\n', 1)[1]
                            .split('\n## Report Alpha\n', 1) for p in (fw, rev)]
        assert forward[0] == reverse[0]
        first, second = [part.strip() for part in forward[1].split('\n## Report Beta\n', 1)]
        assert first != second
        assert [part.strip() for part in reverse[1].split('\n## Report Beta\n', 1)] == [second, first]

    index_before = _registry(root)
    assert rehearse_abc(root, requests_by_seed, make_runner=make_runner) == rows
    assert dispatched == before + after and _registry(root) == index_before
    assert Counter(row['task'] for row in index_before if row['status'] == 'allocated') == dict.fromkeys(rows, 1)
    assert Counter(row['task'] for row in index_before if row['status'] == 'completed') == dict.fromkeys(rows, 1)
    with closing(sqlite3.connect(db)) as connection:
        count, settled, total = connection.execute('SELECT COUNT(*),COUNT(actual_fen),SUM(actual_fen) FROM calls').fetchone()
    assert count == settled == len(dispatched) == 7 * size and total == 3 * count
    (tmp_path / 'l0.json').write_text(json.dumps(l0, ensure_ascii=False, indent=2), encoding='utf-8')
    (tmp_path / 'recovery-proof.json').write_text(json.dumps({
        'synthetic_only': True, 'completed': dict(Counter(task.split('/')[-1] for task in rows)),
        'interrupted_task': interrupted_task, 'interrupted_run_id': interrupted[0], 'skipped_completed': len(saved),
        'before': before, 'resume': after, 'third_start': [], 'events': history, 'packs': packs,
        'l0_reports': len(l0), 'simulated_total_fen': total}, ensure_ascii=False, indent=2), encoding='utf-8')


@pytest.mark.parametrize(('outcome', 'gate_reason', 'c_challenged'), [
    ('clear', 'qualified_support', False),
    ('boundary', 'qualified_conflict', True),
    ('missing', 'incomplete_evidence', True),
    ('wrong_snapshot', 'unqualified_snapshot', True),
    ('unavailable', 'decision_unavailable_review_required', True),
])
def test_course_gate_isolated_from_production_and_routes_saved_forks(tmp_path, monkeypatch, local_run,
                                                                    outcome, gate_reason, c_challenged):
    from experiments.course_study.runners.ab_matrix_runner import rehearse_abc
    from tradingagents.execution.insight_model import InsightUnavailable
    from tradingagents.execution.native_runner import native_identity, validate_native_resume
    from tradingagents.experiments.course_profile import COURSE_MODEL, COURSE_STUDY_VERSION
    from tradingagents.experiments.fork import load_frozen_fork
    from tradingagents.observability.observer import DurableRunObserver
    from tradingagents.research.jev_gate import profile_digest
    from tradingagents.runtime.research_checkpoint import (
        ResearchCheckpointConflict,
        ResearchJournal,
    )

    requests_by_seed, fixture_runner, calls = local_run
    base = next(iter(requests_by_seed.values()))
    root = tmp_path / 'course'
    decisions = []

    def make_runner(observer):
        runner = fixture_runner(observer)
        base_call = runner.caller_factory()
        task = observer.store.read_snapshot(observer.run_id).metadata['ab_rehearsal_task']

        class OfflineCaller:
            def __call__(self, *args, **kwargs):
                return base_call(*args, **kwargs)

            def call_jev_verification(self, insight_id, state, questions):
                assert task.endswith('/C')
                decisions.append(insight_id)
                if outcome == 'unavailable':
                    raise InsightUnavailable('fixture_transport_failure')
                scores = dict.fromkeys(questions, 0.01)
                scores.update(evidence_sufficient=0.85, reasoning_sound=0.91)
                conflict = next(q for q in questions if q.startswith('conflict_'))
                if outcome == 'boundary':
                    scores[conflict] = 0.12
                if outcome == 'missing':
                    scores.pop(conflict)
                snap = 'perplexity/pplx-decider-flash-v1.3-20261112' if outcome != 'wrong_snapshot' else 'wrong'
                return scores, {'model': snap, 'provider': 'Perplexity'}

        runner.caller_factory = lambda **_: OfflineCaller()
        return runner

    def run():
        return rehearse_abc(root, requests_by_seed, make_runner=make_runner, course_jev_study=True)

    if outcome == 'clear':
        original = ResearchJournal.put
        interrupted = []

        def once(journal, key, value):
            original(journal, key, value)
            if key == 'insight.jev_verifications' and value and not interrupted:
                interrupted.append(journal.state['run_id'])
                raise KeyboardInterrupt

        monkeypatch.setattr(ResearchJournal, 'put', once)
        with pytest.raises(KeyboardInterrupt):
            run()
        assert len(decisions) == 1
        assert _registry(root)[-1]['run_id'] == interrupted[0]
    completed = run()
    assert len(decisions) == 1
    by_kind = {task.rsplit('/', 1)[-1]: row for task, row in completed.items()}
    assert len({row['initial_sha256'] for row in by_kind.values()}) == 1
    b_task, = [task for task in completed if task.endswith('/B')]
    c_task, = [task for task in completed if task.endswith('/C')]
    assert (b_task, 'challenge') in calls
    assert ((c_task, 'challenge') in calls) is c_challenged
    store = RunStore(root / 'runs')
    c_run_id = by_kind['C']['run_id']
    c_state = load_checkpoint(store, c_run_id)
    gate = c_state['identity']['jev_gate']
    assert gate['version'] == COURSE_STUDY_VERSION
    profile, = gate['profiles']
    assert (profile['support_min'], profile['conflict_max']) == (0.85, 0.12)
    assert gate['study_digest'] == profile_digest(profile)
    assert c_state['insight.jev_verifications'][decisions[0]]['gate_reason'] == gate_reason
    course_request = replace(base, effective_config={**base.effective_config, 'challenge_enabled': True,
        'stop_after_initial_insights': False, 'jev_verification_enabled': True,
        'jev_model': COURSE_MODEL, 'jev_candidate_limit': 126, 'jev_fallback_model': None})
    assert 'jev_gate' not in native_identity(course_request)  # product runs freeze no gate
    with pytest.raises(ResearchCheckpointConflict, match='unsupported Jev gate'):
        validate_native_resume(store, c_run_id, course_request)
    with pytest.raises(ValueError, match='fixed course Jev profile'):
        native_identity(replace(course_request, effective_config={**course_request.effective_config,
            'jev_fallback_model': 'different-model'}), course_jev_study=True)
    observer = DurableRunObserver(store, c_run_id, development_assertions=False)
    with pytest.raises(ValueError, match='frozen C fork and an explicit caller'):
        NativeRunner(observer, caller_factory=lambda **_: None).run(course_request, course_jev_study=True)
    wrong_fork = load_frozen_fork(store, by_kind['freeze']['run_id'], condition='B', seed=1)
    with pytest.raises(ValueError, match='frozen C fork and an explicit caller'):
        NativeRunner(observer, caller_factory=lambda **_: None).run(course_request, frozen_fork=wrong_fork,
                                                                   course_jev_study=True)
    course_fork = load_frozen_fork(store, by_kind['freeze']['run_id'], condition='C', seed=1)
    with pytest.raises(ValueError, match='frozen C fork and an explicit caller'):
        NativeRunner(observer).run(course_request, frozen_fork=course_fork, course_jev_study=True)
    assert run() == completed and len(decisions) == 1
