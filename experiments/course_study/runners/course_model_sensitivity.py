"""One-off course case: Sun Paper repeat 1, frozen B/C, Kimi downstream only."""

import argparse
import json
import os
from functools import partial
from pathlib import Path

from dotenv import dotenv_values

from experiments.course_study.runners.ab_matrix_runner import _append, _authorize, _verify
from experiments.course_study.runners.course_bailian import (
    ENDPOINT,
    OUTPUT_CAPS,
    OUTPUT_MARGIN,
    guarded_bailian_request,
)
from experiments.course_study.runners.course_bailian_network import (
    bailian_client,
    verify_bailian_direct,
)
from experiments.course_study.runners.course_batch import CourseAudit, sha, write_once
from experiments.course_study.runners.experiment_model_meter import ModelMeterStop, RateCeiling
from tradingagents.execution.insight_model import InsightModelCaller
from tradingagents.execution.models import AnalysisRequest
from tradingagents.execution.native_runner import NativeRunner, native_identity
from tradingagents.experiments.course_profile import COURSE_MODEL
from tradingagents.experiments.fork import load_frozen_fork
from tradingagents.observability.canonical import canonical_sha256
from tradingagents.observability.observer import DurableRunObserver
from tradingagents.research.native_versions import COURSE_AUTHOR_REPLY_REPAIR
from tradingagents.runtime.ownership import own_run_store
from tradingagents.runtime.reports import ReportArtifactWriter
from tradingagents.runtime.research_checkpoint import load_checkpoint
from tradingagents.runtime.run_models import RunSnapshot
from tradingagents.runtime.store import RunStore

TICKER = '002078.SZ'
CUTOFF = '2026-12-01'
PARENT = 'run_20261202T040715607013Z_90a85cc3'
BASELINE = {'B': 'run_20261202T040928876814Z_d80a6e69', 'C': 'run_20261202T041116961969Z_14f36f87'}
INITIAL = 'dedd7d20c9b4bc802ab341891f88046ff5aa84f0bf98340331f5b98407e5ae07'
MODEL = 'kimi-k3.1-pro'
# Beijing official input bound and list prices; output is independently request-capped.
RATE = RateCeiling(1_048_576, OUTPUT_CAPS['challenge'] + OUTPUT_MARGIN, 13, 68)
APPROVAL = {'max_total_fen': 2000, 'max_per_run_fen': 2000}
ARCHIVE_OUT = '2026-12-06-downstream-model-sensitivity'


def _request(arm):
    config = {'course_archived_evidence_only': True, 'evidence_search_enabled': False,
              'course_author_reply_repair': COURSE_AUTHOR_REPLY_REPAIR, 'llm_provider': 'bailian',
              'backend_url': ENDPOINT, 'quick_think_llm': 'deepseek-v4.1-flash-1017',
              'deep_think_llm': 'deepseek-v4.1-flash-1017', 'llm_max_retries': 0,
              'evidence_timeout_seconds': 900, 'insight_review_policy': 'targeted-v1',
              'stop_after_initial_insights': False, 'challenge_enabled': True,
              'jev_verification_enabled': arm == 'C'}
    if arm == 'C':
        config.update(jev_model=COURSE_MODEL, jev_candidate_limit=126, jev_fallback_model=None)
    return AnalysisRequest(TICKER, CUTOFF, effective_config=config)


def _sources(source):
    store = RunStore(source)
    rows = []
    for arm, run_id in BASELINE.items():
        request = _request(arm)
        old = load_checkpoint(store, run_id)
        fork = load_frozen_fork(store, PARENT, condition=arm, seed=1)
        if (old['identity'] != native_identity(request, course_jev_study=arm == 'C')
                or old['experiment_lineage']['initial_sha256'] != INITIAL
                or old['experiment_lineage']['parent_run_id'] != PARENT
                or canonical_sha256(fork.initial.model_dump(mode='json')) != INITIAL
                or old['insight.initial_frozen'] != fork.initial.model_dump(mode='json')
                or len(old['insight.jev_verifications']) != (6 if arm == 'C' else 0)):
            raise ModelMeterStop('baseline identity changed before dispatch')
        rows.append((arm, request, old, fork))
    return rows


class SupplementalCaller(InsightModelCaller):
    def __init__(self, *, arm, old, meter, effective_config, **options):
        self.arm, self.old, self.seen = arm, old, set()
        config = {**effective_config, 'quick_think_llm': MODEL, 'deep_think_llm': MODEL,
                  'stage_models': {'repair': {'provider': 'bailian', 'model': MODEL, 'thinking': 'disabled'}}}
        super().__init__(effective_config=config, request_meter=meter, **options)

    def call_jev_verification(self, insight_id, insight_state, questions):
        if self.arm != 'C' or insight_id in self.seen:
            raise ModelMeterStop('unexpected Jev replay request')
        result = self.old.get(f'insight.jev_verify.{insight_id}')
        if result is None or questions.keys() != result['scores'].keys():
            raise ModelMeterStop('Jev replay questions do not match the archive')
        self.seen.add(insight_id)
        return result['scores'], result['meta']

    def __call__(self, stage, context, *, phase):
        if (stage not in {'challenge', 'synthesis', 'response_event_context', 'response_market_context',
                          'response_operating_quality'} or phase not in {'main', 'repair'}):
            raise ModelMeterStop('stage outside approved supplemental scope')
        if (self.old['insight.jev_verifications'] != self.ledger.journal.state.get('insight.jev_verifications')
                or self.seen != set(self.old['insight.jev_verifications'])):
            raise ModelMeterStop('Jev routing changed before generation')
        return super().__call__(stage, context, phase=phase)


def _deny(*_args):
    raise ModelMeterStop('upstream and search are forbidden')


def run(source, out, *, key, client, offline=False, budget_fen=None, transport_timeout=120):
    rows = _sources(source)
    if not key or (not offline and not out.name.startswith('kimi-bc-live')) or out.resolve().is_relative_to(source.resolve()):
        raise ModelMeterStop('invalid supplemental credential or output binding')
    approval = {**APPROVAL, **({'max_total_fen': budget_fen, 'max_per_run_fen': budget_fen} if budget_fen else {})}
    out.mkdir(mode=0o700, exist_ok=False)
    with own_run_store(out):
        manifest = {**approval, 'mode': 'offline_fixture' if offline else 'live', 'ticker': TICKER,
                    'cutoff': CUTOFF, 'parent_run': PARENT, 'initial_sha256': INITIAL,
                    'baseline': BASELINE, 'model': MODEL, 'input_tokens_ceiling': RATE.input_token_limit,
                    'input_rate': 13, 'output_rate': 68, 'max_completion_tokens': OUTPUT_CAPS,
                    'price_url': 'https://help.aliyun.com/zh/model-studio/kimi-k3-1-pro',
                    'auto_retries': 0, 'jev': 'archive_replay_only', 'phase_repair_thinking': 'disabled'}
        write_once(out / 'manifest.json', manifest)
        audit = CourseAudit(out, approval, sha(manifest), existing=False)
        response_dir = out / 'private_generation_outputs'
        response_dir.mkdir(mode=0o700)
        store = RunStore(out / 'runs')
        registry = out / 'run_registry.jsonl'

        def save_content(run_id, logical, content, finish):
            write_once(response_dir / f'{run_id}--{logical}.json', {'finish_reason': finish, 'content': content})

        wire = partial(guarded_bailian_request, audit, key, client, approved_model=MODEL, rate=RATE,
                       on_response=save_content, transport_timeout=transport_timeout)
        for arm, request, old, fork in rows:
            snapshot = RunSnapshot.create(ticker=TICKER, analysis_date=request.analysis_date,
                metadata={'experiment': sha(manifest), 'downstream_model': MODEL, 'condition': arm})
            run_id = snapshot.run_id
            store.create_run(snapshot)
            identity = {'arm': arm, 'run_id': run_id}
            _append(registry, {**identity, 'status': 'started'})
            canary = old['insight.challenge.main.prompt']

            def meter(called_run, logical, invoke, *, expected_prompt=canary, **request_fields):
                if logical == 'insight.challenge.main':
                    current = load_checkpoint(store, called_run)
                    if current.get(logical + '.prompt') != expected_prompt:
                        raise ModelMeterStop('first Challenge prompt differs from the DeepSeek baseline')
                return wire(called_run, logical, invoke, **request_fields)

            def caller_factory(*, condition=arm, baseline=old, request_meter=meter, **options):
                options['ledger'].journal.put('experiment.downstream_route', {'model': MODEL, 'manifest': sha(manifest)})
                return SupplementalCaller(arm=condition, old=baseline, meter=request_meter, **options)

            try:
                observer = DurableRunObserver(store, run_id, development_assertions=False)
                result = NativeRunner(observer, sources_factory=_deny, search_session_factory=_deny,
                                      caller_factory=caller_factory).run(request, frozen_fork=fork,
                                      publication_authorizer=_authorize, course_jev_study=arm == 'C')
                ReportArtifactWriter(store).publish_final(run_id, result.final_state, TICKER)
                proof = _verify(store, run_id, arm, fork)
                audit.verify()
            except Exception as exc:
                _append(registry, {**identity, 'status': 'stopped', 'error_type': type(exc).__name__})
                raise
            spent = sum(row[3] for row in audit.budget.entries() if row[0] == run_id)
            _append(registry, {**identity, 'status': 'completed', 'reference_fen': spent, **proof})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiments', type=Path)
    parser.add_argument('--credentials-file', type=Path, required=True)
    parser.add_argument('--batch', default='kimi-bc-live')
    parser.add_argument('--transport-timeout', type=int, default=120)
    parser.add_argument('--no-total-cap', action='store_true')
    args = parser.parse_args()
    experiments = args.experiments.resolve()
    if os.environ.get('PYTHON_DOTENV_DISABLED') != '1':
        parser.error('ambient dotenv loading must be disabled')
    key = dotenv_values(args.credentials_file, interpolate=False).get('BAILIAN_API_KEY')
    if not key:
        parser.error('approved local credentials are unavailable')
    source = experiments / '2026-12-01-core-source-capture' / 'wave-04-remaining-core' / 'runs'
    out = experiments / ARCHIVE_OUT / args.batch
    try:
        if out.exists():
            raise ModelMeterStop('live batch already has an archive; do not resend')
        with bailian_client() as (client, backend):
            print(json.dumps(verify_bailian_direct(client, backend)), flush=True)
            run(source, out, key=key, client=client, transport_timeout=args.transport_timeout,
                budget_fen=10**9 if args.no_total_cap else None)
    except (ValueError, KeyError, OSError, ModelMeterStop) as exc:
        parser.exit(2, f'{type(exc).__name__}: supplemental batch stopped; inspect the audit\n')
    print('Both guarded runs completed and audited.')


if __name__ == '__main__':
    main()
