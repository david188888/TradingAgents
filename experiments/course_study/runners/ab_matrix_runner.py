"""Internal A/B and A/B/C batch adapter for offline rehearsal with injected NativeRunner transports.

Not a live entry point: real dispatch still requires a locked manifest and a monetary
budget barrier before each provider dispatch, not merely a per-task plan.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from time import monotonic

from tradingagents.execution.native_runner import (
    NativeResumeGuard,
    native_identity,
    validate_native_resume,
)
from tradingagents.experiments.course_profile import COURSE_MODEL
from tradingagents.experiments.fork import load_frozen_fork
from tradingagents.observability.canonical import canonical_sha256
from tradingagents.observability.observer import DurableRunObserver
from tradingagents.runtime.insight_artifacts import read_insight_publication
from tradingagents.runtime.ownership import own_run_store
from tradingagents.runtime.reports import ReportArtifactWriter, build_markdown_from_native_record
from tradingagents.runtime.research_checkpoint import load_checkpoint
from tradingagents.runtime.run_models import RunSnapshot, utc_timestamp
from tradingagents.runtime.store import RunStore


def _append(path: Path, entry: dict) -> dict:
    row = {'at': utc_timestamp(), **entry}
    with path.open('a', encoding='utf-8') as file:
        file.write(json.dumps(row, ensure_ascii=False) + '\n')
        file.flush()
        os.fsync(file.fileno())
    return row


class SimulatedMeteredCaller:
    """Meter the offline caller only. Keys identify one logical call in this rehearsal.

    A missing reply leaves its full reservation intact. Do not wrap a live client:
    these synthetic prices do not bound provider spending or transport retries.
    """

    def __init__(self, caller, budget, run_id, *, reserve_fen, charge_fen):
        if type(charge_fen) is not int or type(reserve_fen) is not int or not 0 <= charge_fen <= reserve_fen:
            raise ValueError('invalid simulated charge')
        self.caller, self.budget, self.run_id = caller, budget, run_id
        self.reserve_fen, self.charge_fen = reserve_fen, charge_fen

    def _call(self, key, operation, *args, **kwargs):
        self.budget.reserve(self.run_id, key, self.reserve_fen)
        result = operation(*args, **kwargs)
        self.budget.settle(self.run_id, key, self.charge_fen)
        return result

    def __call__(self, stage, context, *, phase):
        return self._call(f'{stage}/{phase}', self.caller, stage, context, phase=phase)

    def call_jev_verification(self, insight_id, state, questions):
        return self._call(f'jev/{insight_id}', self.caller.call_jev_verification, insight_id, state, questions)


def _request_for(base_request, kind):
    return replace(base_request, effective_config={**base_request.effective_config,
                   'stop_after_initial_insights': kind == 'freeze',
                   'challenge_enabled': kind in ('B', 'C'), 'jev_verification_enabled': kind == 'C'})


def _authorize(journal):
    journal.put('publication_authorized', True)


def _verify(store, run_id, kind, fork):
    state = load_checkpoint(store, run_id)
    if kind == 'freeze':
        initial = load_frozen_fork(store, run_id, condition='A', seed=1).initial
        if not any(item.status == 'accepted' for item in initial.insights):
            raise ValueError('upstream freeze has no accepted insights')
        if state.get('native_publication_candidate') is not None:
            raise ValueError('upstream freeze produced a report')
        return {'initial_sha256': canonical_sha256(state['insight.initial_frozen']), 'stages': initial.stages}

    report = read_insight_publication(store, run_id)
    lineage = state.get('experiment_lineage', {})
    initial_hash = canonical_sha256(fork.initial.model_dump(mode='json'))
    if (lineage.get('parent_run_id'), lineage.get('condition'), lineage.get('seed'), lineage.get('initial_sha256')) != (
        fork.parent_run_id, kind, fork.seed, initial_hash
    ) or canonical_sha256(state.get('insight.initial_frozen')) != initial_hash:
        raise ValueError('published report does not match its frozen parent')
    if report.synthesis is None:
        raise ValueError('published report lacks synthesis')
    path = store.root / run_id / 'reports' / 'complete_report.md'
    if not path.is_file() or path.read_text(encoding='utf-8') != build_markdown_from_native_record(report):
        raise ValueError('published report Markdown missing or inconsistent')
    return {'initial_sha256': initial_hash, 'report': path.relative_to(store.root).as_posix(), 'stages': report.stages}


def rehearse_ab(root, requests, *, make_runner, progress=None):
    return _rehearse(root, requests, make_runner, progress, include_c=False)


def rehearse_abc(root, requests, *, make_runner, progress=None, rehearsal_inputs=None, course_jev_study=False):
    """Offline A/B/C recovery exercise. Reuse only the frozen parent across arms."""
    return _rehearse(root, requests, make_runner, progress, include_c=True, rehearsal_inputs=rehearsal_inputs,
                     course_jev_study=course_jev_study)


def _rehearse(root, requests, make_runner, progress, *, include_c, rehearsal_inputs=None, course_jev_study=False,
              setup=None, recovery_fork=None):
    """Run one freeze and each selected condition with explicitly injected transports.

    A hard failure is sticky; a clean interruption resumes via NativeRunner.
    ``setup`` allows the isolated course launcher to verify its independent ledger
    under the same exclusive lock, before any task allocation or dispatch.
    """
    if not requests or any(ticker != request.ticker or type(seed) is not int or seed not in (1, 2)
                           for (ticker, seed), request in requests.items()):
        raise ValueError('invalid A/B rehearsal request identities')
    if len({request.analysis_date for request in requests.values()}) != 1:
        raise ValueError('an A/B batch requires one shared cutoff')
    root = Path(root)
    if recovery_fork is not None and (include_c or course_jev_study or setup is None or rehearsal_inputs is None
                                      or recovery_fork.condition != 'B'
                                      or set(requests) != {(recovery_fork.initial.ticker, recovery_fork.seed)}):
        raise ValueError('recovery permits only the one audited B fork')
    kinds = ('B',) if recovery_fork else ('freeze', 'A', 'B', 'C') if include_c else ('freeze', 'A', 'B')
    tasks = [(f'{ticker}/s{seed}/{kind}', ticker, seed, kind, _request_for(request, kind))
             for (ticker, seed), request in sorted(requests.items()) for kind in kinds]
    if course_jev_study:
        tasks = [(key, ticker, seed, kind, replace(request, effective_config={**request.effective_config,
                  'jev_model': COURSE_MODEL, 'jev_candidate_limit': 126, 'jev_fallback_model': None}))
                 if kind == 'C' else (key, ticker, seed, kind, request) for key, ticker, seed, kind, request in tasks]
    task_identities = {key: native_identity(request, course_jev_study=course_jev_study and kind == 'C')
                       for key, _, _, kind, request in tasks}
    fingerprint = canonical_sha256(task_identities)
    if rehearsal_inputs is not None:
        # Tariff keys include "token". Redacting them before hashing would hide a price change.
        inputs = json.dumps(rehearsal_inputs, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        fingerprint = canonical_sha256({'tasks_sha256': fingerprint, 'rehearsal_inputs_sha256': sha256(inputs).hexdigest()})
    index = root / 'run_registry.jsonl'
    with own_run_store(root):
        store = RunStore(root / 'runs')
        mode = ('course_b_recovery' if recovery_fork else 'course_abc' if setup is not None
                else 'offline_abc_rehearsal' if include_c else 'offline_ab_rehearsal')
        header = {'status': 'batch', 'mode': mode, 'batch_sha256': fingerprint}
        rows = [json.loads(line) for line in index.read_text(encoding='utf-8').splitlines()] if index.exists() else []
        if rows and any(rows[0].get(key) != value for key, value in header.items()):
            raise ValueError('batch identities changed; use a new batch directory')
        verify_receipts = setup(fingerprint, rows) if setup is not None else None
        if not rows:
            _append(index, header)
        latest = {row['task']: row for row in rows[1:]}
        for key, ticker, seed, kind, request in tasks:
            previous = latest.get(key)
            if recovery_fork:
                parent, fork = recovery_fork.parent_run_id, recovery_fork
            else:
                parent = None if kind == 'freeze' else latest[f'{ticker}/s{seed}/freeze']['run_id']
                fork = load_frozen_fork(store, parent, condition=kind, seed=seed) if parent is not None else None
            if previous and previous['status'] == 'failed':
                raise ValueError(f'{key} already failed; refusing automatic retry')
            snapshot = RunSnapshot.create(ticker=ticker, analysis_date=request.analysis_date,
                                          run_id=previous['run_id'] if previous else None,
                                          metadata={'ab_rehearsal_task': key, 'ab_rehearsal_batch': fingerprint})
            run_id = snapshot.run_id
            meta = {'task': key, 'run_id': run_id, 'parent_run_id': parent}
            if previous is None:
                _append(index, {**meta, 'status': 'allocated'})
            if (store.root / run_id).exists():
                saved = store.read_snapshot(run_id)
                if (saved.ticker, saved.analysis_date, saved.metadata) != (
                    snapshot.ticker, snapshot.analysis_date, snapshot.metadata
                ):
                    raise ValueError(f'{key} run binding does not match the batch')
            elif previous and previous['status'] != 'allocated':
                raise ValueError(f'{key} run store is missing')
            else:
                store.create_run(snapshot)
            course_arm = course_jev_study and kind == 'C'
            if previous and previous['status'] == 'completed':
                validate_native_resume(store, run_id, request, course_jev_study=course_arm)
                if any(previous.get(k) != v for k, v in _verify(store, run_id, kind, fork).items()):
                    raise ValueError(f'{key} completion evidence changed')
                if progress:
                    progress({**meta, 'status': 'skipped_completed'})
                continue

            state = load_checkpoint(store, run_id)
            options = {'checkpoint_guard': NativeResumeGuard()} if state is not None else {}
            if fork is not None:
                options.update(frozen_fork=fork, publication_authorizer=_authorize)
            if course_arm:
                options['course_jev_study'] = True
            started = monotonic()
            _append(index, {**meta, 'status': 'running'})
            if progress:
                progress({**meta, 'status': 'running'})
            try:
                observer = DurableRunObserver(store, run_id, development_assertions=False)
                result = make_runner(observer).run(request, **options)
                if fork is not None:
                    ReportArtifactWriter(store).publish_final(run_id, result.final_state, ticker)
                proof = _verify(store, run_id, kind, fork)
                if verify_receipts is not None:
                    verify_receipts()
            except (Exception, KeyboardInterrupt) as exc:
                status = 'interrupted' if isinstance(exc, KeyboardInterrupt) else 'failed'
                entry = {**meta, 'status': status, 'error_type': type(exc).__name__,
                         'elapsed_seconds': round(monotonic() - started, 3)}
                _append(index, entry)
                if progress:
                    progress(entry)
                raise
            entry = {**meta, **proof, 'status': 'completed', 'elapsed_seconds': round(monotonic() - started, 3)}
            latest[key] = _append(index, entry)
            if progress:
                progress(latest[key])
        return latest
