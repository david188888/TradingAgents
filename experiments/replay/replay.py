"""Replay a saved V9 parent under named product variants and compare the results.

``--boundary initial`` (default) reruns the downstream of a committed initial-insight freeze;
``--boundary evidence`` reruns the specialists and everything after them on the parent's saved evidence,
recording supplement requests as gaps (``--supplements off``, the default) or serving them only from the
parent's saved supplement results (``--supplements cached``).
Dry run by default: it validates the parent and every variant and prints the planned model calls.
Only ``--execute`` dispatches models, and children are written only under the explicit ``--out``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import monotonic

from experiments.course_study.eval.l0_rules import evaluate_l0
from experiments.course_study.eval.normalize import evaluation_catalog, normalize_report
from experiments.course_study.eval.schemas import EvidenceBundle
from experiments.replay import evidence_boundary
from scripts.summarize_v9_usage import summarize
from tradingagents.execution.models import AnalysisRequest
from tradingagents.execution.native_runner import NativeResumeGuard, NativeRunner, native_identity
from tradingagents.experiments.fork import load_variant_fork
from tradingagents.observability.observer import DurableRunObserver
from tradingagents.runtime.insight_artifacts import read_insight_publication
from tradingagents.runtime.reports import ReportArtifactWriter
from tradingagents.runtime.research_checkpoint import load_checkpoint
from tradingagents.runtime.run_models import RunSnapshot
from tradingagents.runtime.store import RunStore
from tradingagents.web.audit_projection import _model_usage


def _no_upstream_io(*_args, **_kwargs):
    raise RuntimeError('a downstream replay must not collect evidence or search')


def child_request(fork, overlay):
    """The parent's frozen request with the variant overlay; checked by the product identity rules."""
    identity = fork.parent_identity
    config = {**identity['config'], **overlay, 'stop_after_initial_insights': False}
    request = AnalysisRequest(identity['ticker'], identity['cutoff'], effective_config=config,
                              research_question=fork.initial.focus_question)
    child_identity = native_identity(request)
    fork.check(child_identity, request)
    return request, child_identity


def planned_calls(accepted, focus, identity):
    """Downstream logical model calls per Audit Center stage as (min, max); provider retries are not counted."""
    challenge = identity.get('challenge_enabled', True) and bool(accepted)
    jev = challenge and identity['jev_verification_enabled']
    roles = len({item.role for item in accepted}) if challenge else 0
    focus = int(focus)
    # Jev may clear every target, leaving Challenge without a call; each repair runs only on invalid output.
    stages = {'decision_verification': (len(accepted), len(accepted)) if jev else (0, 0),
              'challenge_response': (0 if jev else int(challenge), int(challenge) + roles),
              'synthesis': (1, 1), 'repair': (0, int(challenge) + 1), 'focus_response': (focus, focus)}
    return {'accepted_initial_insights': len(accepted), 'stages': stages,
            'total': [sum(low for low, _ in stages.values()), sum(high for _, high in stages.values())]}


# What an executed replay writes into --out; the variants file may share --out only under another name.
OUTPUT_NAMES = {'runs', 'reports', 'replay_summary.json', 'replay_summary.md', 'pack_registry.json'}


def _out_store(out, parent_store, variants=None):
    out, parent = out.resolve(), parent_store.resolve()
    user_data = (Path.home() / '.tradingagents').resolve()
    if out in (user_data, parent) or user_data in out.parents or parent in out.parents or out in parent.parents:
        raise ValueError('--out must be outside ~/.tradingagents and separate from the parent store')
    kept = {variants.resolve()} if variants is not None and variants.name not in OUTPUT_NAMES else set()
    if out.exists() and set(out.iterdir()) - kept:
        raise ValueError('--out must be new, empty or hold only the variants file; '
                         'it will not overwrite an earlier replay')
    return out


def _evidence_row(fork, name, repeat, overlay, supplements):
    if not isinstance(name, str) or not name.isidentifier() or not isinstance(overlay, dict):
        raise ValueError('invalid replay variant, overlay field or repeat')
    request, identity = evidence_boundary.child_request(fork, overlay)
    # Downstream bounds are an estimate: they assume the parent's count of accepted initial Insights.
    calls = planned_calls(fork.parent_accepted, bool(request.research_question), identity)
    upstream = evidence_boundary.planned_upstream_calls(fork, identity, supplements)
    stages = {**upstream, **calls['stages'],
              'repair': tuple(map(sum, zip(upstream['repair'], calls['stages']['repair'], strict=True)))}
    return {'variant': name, 'repeat': repeat, 'overlay': overlay, 'boundary': 'evidence', 'fork': fork,
            'request': request, 'identity': identity, 'accepted_initial_insights': len(fork.parent_accepted),
            'stages': stages, 'total': [sum(low for low, _ in stages.values()), sum(high for _, high in stages.values())],
            'supplements': supplements,
            'cached_supplements': {'web_search': len(fork.search), 'capability': len(fork.capability)}
            if supplements == 'cached' else None,
            'identity_drift': evidence_boundary.identity_drift(fork.parent_identity, identity)}


def plan(parent_store, parent_run_id, variants, *, repeats=1, boundary='initial', supplements='off'):
    store = RunStore(parent_store)
    rows = []
    fork = evidence_boundary.load_evidence_fork(store, parent_run_id) if boundary == 'evidence' else None
    for name, overlay in variants.items():
        for repeat in range(1, repeats + 1):
            if fork is not None:
                rows.append(_evidence_row(fork, name, repeat, overlay, supplements))
                continue
            frozen = load_variant_fork(store, parent_run_id, variant=name, overlay=overlay, seed=repeat)
            request, identity = child_request(frozen, overlay)
            accepted = [item for item in frozen.initial.insights if item.status == 'accepted']
            focus = bool(frozen.initial.focus_question and frozen.initial.merged.evidence)
            rows.append({'variant': name, 'repeat': repeat, 'overlay': overlay, 'boundary': 'initial', 'fork': frozen,
                         'request': request, **planned_calls(accepted, focus, identity)})
    return rows


def _authorize(journal):
    journal.put('publication_authorized', True)


def _metrics(report, checkpoint, rates, parent_checkpoint):
    usage = _model_usage(checkpoint, None)
    accepted = [item for item in report.insights if item.status == 'accepted']
    synthesis = report.synthesis
    normalized = normalize_report('tradingagents', report, anon_id='RPT-000', company_name=report.ticker)
    l0 = evaluate_l0(normalized, EvidenceBundle(merged=evaluation_catalog(report)))
    priced = summarize(checkpoint, rates or {'models': {}}, parent_checkpoint=parent_checkpoint)
    return {
        'usage': usage.model_dump(mode='json'),
        'jev': priced['jev'], 'cost_split': priced['cost_split'] if rates else None,
        'accepted_insights': len(accepted),
        'cited_insights': len(synthesis.insight_ids) if synthesis else 0,
        'stance': ('unrated' if synthesis.stance is None else synthesis.stance) if synthesis else 'no_synthesis',
        'stages': report.stages, 'gaps': list(report.gaps),
        'l0': {'future_leakage': l0.future_leakage_count, 'invalid_citations': len(l0.invalid_citations),
               'unmatched_numbers': len(l0.unmatched_numbers), 'numeric_mentions': l0.numeric_mentions,
               'total_citations': l0.total_citations, 'citation_validity_rate': l0.citation_validity_rate,
               'numeric_traceability_rate': l0.numeric_traceability_rate},
    }


def execute(rows, parent_store, parent_run_id, out, *, caller_factory=None, rates=None):
    """Run each planned child into ``out/runs``; a failed child is recorded and the rest continue."""
    store = RunStore(out / 'runs')
    (out / 'reports').mkdir(exist_ok=True)
    parent_checkpoint = load_checkpoint(RunStore(parent_store), parent_run_id)
    children = []
    for row in rows:
        request = row['request']
        config = request.effective_config
        snapshot = RunSnapshot.create(
            ticker=request.ticker, analysis_date=request.analysis_date,
            output_language=str(config.get('output_language') or 'English'),
            llm_provider=str(config.get('llm_provider') or ''), quick_think_llm=str(config.get('quick_think_llm') or ''),
            deep_think_llm=str(config.get('deep_think_llm') or ''),
            metadata={'replay_parent_run_id': parent_run_id, 'replay_variant': row['variant'],
                      'replay_repeat': row['repeat']})
        store.create_run(snapshot)
        child = {'variant': row['variant'], 'repeat': row['repeat'], 'overlay': row['overlay'],
                 'run_id': snapshot.run_id}
        started = monotonic()
        evidence = row['boundary'] == 'evidence'
        replayer = evidence_boundary.SupplementReplay(row['fork'], row['supplements']) if evidence else None
        try:
            observer = DurableRunObserver(store, snapshot.run_id, development_assertions=False)
            if evidence:
                evidence_boundary.seed_child(observer, row['fork'], row['identity'])
                runner = NativeRunner(observer, caller_factory=caller_factory, sources_factory=_no_upstream_io,
                                      search_session_factory=lambda: None, search_supplement=replayer.search,
                                      capability_supplement=replayer.capability)
                # The runner resumes after evidence collection because the checkpoint holds the parent's record.
                result = runner.run(request, checkpoint_guard=NativeResumeGuard(), publication_authorizer=_authorize)
            else:
                runner = NativeRunner(observer, caller_factory=caller_factory, sources_factory=_no_upstream_io,
                                      search_session_factory=_no_upstream_io)
                result = runner.run(request, frozen_fork=row['fork'], publication_authorizer=_authorize)
            ReportArtifactWriter(store).publish_final(snapshot.run_id, result.final_state, request.ticker)
        except Exception as exc:  # noqa: BLE001 - one failed variant must not hide the others
            child.update(status='failed', error_type=type(exc).__name__)
        else:
            child['status'] = 'completed'
        child['elapsed_seconds'] = round(monotonic() - started, 3)
        if evidence:
            child['supplements'] = row['supplements']
            child['supplement_replay'] = replayer.log
        checkpoint = load_checkpoint(store, snapshot.run_id)
        if child['status'] == 'completed':
            report = read_insight_publication(store, snapshot.run_id)
            path = out / 'reports' / f'{row["variant"]}-r{row["repeat"]}.json'
            path.write_text(report.model_dump_json(indent=2), encoding='utf-8')
            # An evidence-boundary child reruns the parent's specialists, so their cost is its own.
            child.update(report=str(path), **_metrics(report, checkpoint, rates,
                                                      None if evidence else parent_checkpoint))
        elif checkpoint is not None:
            child['usage'] = _model_usage(checkpoint, None).model_dump(mode='json')
        children.append(child)
    return children


def _tokens(metric, calls):
    if metric['value'] is None:
        return 'unknown'
    return str(metric['value']) if metric['known_attempts'] == calls else f'≥{metric["value"]} ({metric["known_attempts"]}/{calls} known)'


def comparison_markdown(summary):
    lines = [f'# Replay of `{summary["parent_run_id"]}`', '',
             '| Variant | Repeat | Status | Calls | Input tokens | Output tokens | Elapsed s | L0 leak / bad cite / unmatched num '
             '| Accepted | Cited | Stance |', '|' + ' --- |' * 11]
    for child in summary['children']:
        total = (child.get('usage') or {}).get('research_total')
        l0 = child.get('l0')
        lines.append('| ' + ' | '.join(str(value) for value in (
            child['variant'], child['repeat'], child['status'] if child['status'] == 'completed'
            else f'failed ({child["error_type"]})', total['calls'] if total else 0,
            _tokens(total['input_tokens'], total['calls']) if total else 'unknown',
            _tokens(total['output_tokens'], total['calls']) if total else 'unknown', child['elapsed_seconds'],
            f'{l0["future_leakage"]} / {l0["invalid_citations"]} / {l0["unmatched_numbers"]}' if l0 else '-',
            child.get('accepted_insights', '-'), child.get('cited_insights', '-'), child.get('stance', '-'))) + ' |')
    lines += ['', '## Tokens by stage', '', '| Variant | Repeat | Stage | Calls | Input | Output | Cached |',
              '|' + ' --- |' * 7]
    for child in summary['children']:
        for stage in (child.get('usage') or {}).get('stages', ()):
            lines.append(f'| {child["variant"]} | {child["repeat"]} | {stage["stage_id"]} | {stage["calls"]} | '
                         f'{_tokens(stage["input_tokens"], stage["calls"])} | '
                         f'{_tokens(stage["output_tokens"], stage["calls"])} | '
                         f'{_tokens(stage["cached_tokens"], stage["calls"])} |')
    replayed = [child for child in summary['children'] if 'supplement_replay' in child]
    if replayed:
        lines += ['', '## Supplement replay', '', '| Variant | Repeat | Supplements | Cache hits | Gaps (not dispatched) |',
                  '|' + ' --- |' * 5]
        for child in replayed:
            hits = sum(item['hit'] for item in child['supplement_replay'])
            lines.append(f'| {child["variant"]} | {child["repeat"]} | {child["supplements"]} | {hits} | '
                         f'{len(child["supplement_replay"]) - hits} |')
    return '\n'.join(lines) + '\n'


def write_summary(out, parent_store, parent_run_id, children):
    summary = {'parent_store': str(parent_store), 'parent_run_id': parent_run_id, 'children': children}
    (out / 'replay_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (out / 'replay_summary.md').write_text(comparison_markdown(summary), encoding='utf-8')
    # Input for experiments.course_study.eval.pack_builder; it pairs only its own A/B/C/K/CC labels today.
    registry = {'reports': [{'source_type': 'tradingagents', 'condition': child['variant'], 'seed': child['repeat'],
                             'ticker': json.loads(Path(child['report']).read_text(encoding='utf-8'))['ticker'],
                             'report': child['report'], 'run_store': str(out / 'runs')}
                            for child in children if child['status'] == 'completed']}
    (out / 'pack_registry.json').write_text(json.dumps(registry, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return summary


def main(argv=None, *, caller_factory=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--parent-store', type=Path, required=True, help='Run store holding the frozen parent (read only)')
    parser.add_argument('--parent-run', required=True,
                        help='Parent run ID: a stop_after_initial_insights freeze, or any saved run for --boundary evidence')
    parser.add_argument('--boundary', choices=('initial', 'evidence'), default='initial',
                        help='Fork after the initial Insights (default) or after evidence collection')
    parser.add_argument('--variants', type=Path, required=True,
                        help='JSON object: variant name -> config overlay, e.g. {"baseline": {}, "no_challenge": '
                             '{"challenge_enabled": false}}')
    parser.add_argument('--out', type=Path, required=True,
                        help='New or empty directory for child runs and summaries; it may already hold the variants file')
    parser.add_argument('--supplements', choices=evidence_boundary.SUPPLEMENT_MODES,
                        help='Evidence boundary only: record every supplement request as a gap (off, default) or '
                             'serve exact matches from the parent (cached)')
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--rates', type=Path, help='Explicit rate scenario for cost references')
    parser.add_argument('--execute', action='store_true', help='Dispatch model calls; without it only plan')
    args = parser.parse_args(argv)
    variants = json.loads(args.variants.read_text(encoding='utf-8'))
    if not isinstance(variants, dict) or not variants or args.repeats < 1:
        parser.error('--variants must be a nonempty JSON object and --repeats at least 1')
    if not args.parent_store.is_dir():
        parser.error('--parent-store must be an existing run store')
    if args.supplements and args.boundary != 'evidence':
        parser.error('--supplements applies only to --boundary evidence')
    supplements = args.supplements or 'off'
    try:
        out = _out_store(args.out, args.parent_store, args.variants)
        rows = plan(args.parent_store, args.parent_run, variants, repeats=args.repeats, boundary=args.boundary,
                    supplements=supplements)
    except ValueError as exc:
        parser.error(str(exc))
    rates = json.loads(args.rates.read_text(encoding='utf-8')) if args.rates else None
    planned = [{key: row[key] for key in ('variant', 'repeat', 'overlay', 'accepted_initial_insights', 'stages', 'total',
                                          'supplements', 'cached_supplements', 'identity_drift') if key in row}
               for row in rows]
    low, high = sum(row['total'][0] for row in rows), sum(row['total'][1] for row in rows)
    print(json.dumps({'parent_run_id': args.parent_run, 'boundary': args.boundary, 'children': planned,
                      'logical_model_calls': [low, high], 'execute': args.execute}, ensure_ascii=False, indent=2))
    if not args.execute:
        print('Dry run: nothing was written and no model was called. Re-run with --execute to dispatch.')
        return None
    out.mkdir(parents=True, exist_ok=True)
    children = execute(rows, args.parent_store, args.parent_run, out, caller_factory=caller_factory, rates=rates)
    summary = write_summary(out, args.parent_store, args.parent_run, children)
    print(comparison_markdown(summary))
    return summary


if __name__ == '__main__':
    main()
