"""Rebuild paper metrics and tables from saved judge outputs."""

import argparse
import json
from collections import defaultdict
from difflib import SequenceMatcher
from math import fsum
from pathlib import Path

from tradingagents.agents.schemas._insight import InsightReport
from tradingagents.runtime.research_checkpoint import load_checkpoint
from tradingagents.runtime.store import RunStore

from .normalize import evaluation_catalog
from .schemas import DIMENSIONS, WEIGHTS, PairJudgement, SingleJudgement, pair_task_ids
from .validate_judge import load_json, validate

ERROR_VERDICTS = {'unsupported', 'contradicted', 'future_leakage'}
PAIR_LABELS = {'challenge': 'B vs. A', 'jev_gate': 'C vs. B', 'external_cc': 'C vs. Claude Code',
               'external_k': 'C vs. Kimi'}


def claim_error_rate(judgement):
    verdicts = [claim.verdict for claim in judgement.claims]
    errors = sum(verdict in ERROR_VERDICTS for verdict in verdicts)
    strict = sum(verdict in ERROR_VERDICTS | {'partial'} for verdict in verdicts)
    return errors / len(verdicts), strict / len(verdicts)


def weighted_quality(judgement):
    return sum(WEIGHTS[name] * judgement.dimensions[name].score for name in DIMENSIONS)


def _mean(values):
    return sum(values) / len(values) if values else None


def _by_company(rows):
    companies = defaultdict(list)
    for row in rows:
        companies[row['ticker']].append(row)
    return companies


def _company_mean(companies, metric):
    return _mean([_mean([r[metric] for r in items]) for items in companies.values()])


def _condition_metrics(rows):
    companies = _by_company(rows)
    seed_errors = {
        seed: {r['ticker']: r['claim_error_rate'] for r in rows if r['seed'] == seed}
        for seed in (1, 2)
    }
    first, second = seed_errors[1], seed_errors[2]
    seed_means = {f'seed_{seed}_claim_error_rate': _mean(list(errors.values()))
                  for seed, errors in seed_errors.items()}
    # Only compare equally covered seed means; partial runs may lack one side for a company.
    seed_spread = (abs(seed_means['seed_1_claim_error_rate'] - seed_means['seed_2_claim_error_rate'])
                   if first and first.keys() == second.keys() else None)
    metrics = {
        'reports': len(rows), 'companies': len(companies),
        **{field: _company_mean(companies, field)
           for field in ('claim_error_rate', 'strict_claim_error_rate', 'quality')},
        'critical_error_rate': _company_mean(companies, 'critical'),
        **seed_means,
        'seed_spread': seed_spread,
        'mean_within_company_seed_spread': _mean(
            [abs(first[ticker] - second[ticker]) for ticker in sorted(first.keys() & second.keys())]
        ),
    }
    for field, total in (('cost_cny', 'total_cost_cny'), ('upstream_cost_cny', 'upstream_cost_cny'),
                         ('downstream_cost_cny', 'downstream_cost_cny')):
        values = [r[field] for r in rows]
        metrics[total] = fsum(values) if all(v is not None for v in values) else None
    for field in ('section_completeness', 'specialist_success_rate'):
        measured = _by_company([r for r in rows if r[field] is not None])
        metrics[field] = _company_mean(measured, field)
        metrics[f'{field}_reports'] = sum(len(items) for items in measured.values())
    metrics['full_section_reports'] = (sum(r['section_completeness'] == 1 for r in rows)
                                       if metrics['section_completeness_reports'] else None)
    return metrics


def aggregate_singles(judgements, blind):
    rows = []
    for anon, judgement in judgements.items():
        record = blind['packs'][anon]
        error, strict = claim_error_rate(judgement)
        rows.append({'anon_id': anon, 'ticker': record['ticker'], 'condition': record['condition'],
                     'seed': record['seed'], 'tier': record.get('tier'), 'industry': record.get('industry'),
                     'claim_error_rate': error, 'strict_claim_error_rate': strict,
                     'quality': weighted_quality(judgement), 'critical': bool(judgement.critical_errors),
                     'claims': len(judgement.claims),
                     'cost_cny': record.get('total_cost_cny'),
                     'upstream_cost_cny': record.get('upstream_cost_cny'),
                     'downstream_cost_cny': record.get('downstream_cost_cny'),
                     'section_completeness': record.get('section_completeness'),
                     'specialist_success_rate': record.get('specialist_success_rate')})
    by_condition = {}
    for condition in sorted({row['condition'] for row in rows}):
        subset = [row for row in rows if row['condition'] == condition]
        by_condition[condition] = _condition_metrics(subset)
        by_condition[condition]['dimension_means'] = _dimension_means(subset, judgements)
    return rows, by_condition


def aggregate_industry_tiers(rows):
    grouped = defaultdict(list)
    for row in rows:
        tier = 'hot' if row['tier'] == 'popular' else row['tier']
        if tier in ('hot', 'cold'):
            grouped[row['condition'], tier].append(row)
    summary = []
    for (condition, tier), items in sorted(grouped.items()):
        companies = _by_company(items)
        summary.append({'condition': condition, 'tier': tier, 'reports': len(items),
                        'companies': len(companies),
                        'claim_error_rate': _company_mean(companies, 'claim_error_rate'),
                        'quality': _company_mean(companies, 'quality')})
    return summary


def _dimension_means(subset, judgements):
    stored = {name: [] for name in DIMENSIONS}
    for row in subset:
        judgement = judgements[row['anon_id']]
        for name in DIMENSIONS:
            stored[name].append(judgement.dimensions[name].score)
    return {name: _mean(values) for name, values in stored.items()}


def aggregate_pairs(pairs, blind):
    by_reason = defaultdict(list)
    for item in blind['pairs']:
        forward_id, reverse_id = pair_task_ids(item)
        forward, reverse = pairs.get(forward_id), pairs.get(reverse_id)
        if forward is None or reverse is None:
            continue
        alpha = forward.overall_winner
        mirrored = {'Alpha': 'Beta', 'Beta': 'Alpha', 'Tie': 'Tie'}[reverse.overall_winner]
        if alpha == mirrored:
            outcome = 'Win Alpha' if alpha == 'Alpha' else 'Win Beta' if alpha == 'Beta' else 'Tie (agreed)'
        else:
            outcome = 'Tie (position_flip)'
        by_reason[item['reason']].append({'pair_id': item['pair_id'], 'outcome': outcome,
                                         'position_consistent': alpha == mirrored})
    summary = {}
    for reason, items in by_reason.items():
        summary[reason] = {
            'label': PAIR_LABELS.get(reason, reason), 'pairs': len(items),
            'alpha_wins': sum(row['outcome'] == 'Win Alpha' for row in items),
            'beta_wins': sum(row['outcome'] == 'Win Beta' for row in items),
            'ties_agreed': sum(row['outcome'] == 'Tie (agreed)' for row in items),
            'position_flips': sum(row['outcome'] == 'Tie (position_flip)' for row in items),
            'position_consistency': sum(row['position_consistent'] for row in items) / len(items),
        }
    return summary


def _load_state(run_store, run_id):
    return load_checkpoint(RunStore(Path(run_store)), run_id)


def jev_analysis(judgements, blind, *, threshold=0.5):
    """Map judged errors back to saved Insights; ambiguous claims stay unmapped."""
    cases, bypassed_total, bypassed_with_error, unmapped = [], 0, 0, 0
    for anon, judgement in judgements.items():
        record = blind['packs'][anon]
        if record['condition'] != 'C' or not record.get('run_store') or not record.get('report'):
            continue
        native = InsightReport.model_validate_json(Path(record['report']).read_text(encoding='utf-8'))
        state = _load_state(record['run_store'], native.run_id)
        if state is None or not state.get('insight.jev_verifications'):
            continue
        merged = evaluation_catalog(native)
        fact_of_ref = {card.ref: card.fact_id for card in merged.evidence}
        active = {item.insight_id: item for item in native.insights if item.status == 'accepted'}
        cleared = {key for key, value in state['insight.jev_verifications'].items()
                   if value.get('risk_level') == 'jev_clear' and key in active}
        bypassed_total += len(cleared)
        caught = defaultdict(list)
        for claim in judgement.claims:
            if claim.verdict not in ERROR_VERDICTS:
                continue
            cited = {fact_of_ref[ref] for ref in claim.evidence_refs if ref in fact_of_ref}
            scored = sorted(((SequenceMatcher(None, claim.claim_text, item.rendered.claim).ratio(), key)
                             for key, item in active.items()
                             if cited & set(item.fact_ids)), reverse=True)
            if not scored or scored[0][0] < threshold or (len(scored) > 1 and scored[0][0] == scored[1][0][0]):
                unmapped += 1
                continue
            caught[scored[0][1]].append(claim.claim_id)
        for insight_id, claims in caught.items():
            bypassed_with_error += insight_id in cleared
            cases.append({'report': anon, 'ticker': record['ticker'], 'insight_id': insight_id,
                          'jev_cleared': insight_id in cleared, 'error_claims': claims,
                          'claim_text': active[insight_id].rendered.claim})
    return {'bypassed_insights': bypassed_total, 'bypassed_with_judged_error': bypassed_with_error,
            'bypass_false_negative_rate': (bypassed_with_error / bypassed_total) if bypassed_total else None,
            'unmapped_error_claims': unmapped, 'cases': cases}


def _tex(path: Path, caption: str, label: str, header, rows):
    lines = [r'\begin{table}[htbp]', r'\centering', rf'\caption{{{caption}}}', rf'\label{{{label}}}',
             r'\begin{tabular}{' + 'l' + 'r' * (len(header) - 1) + '}', r'\toprule',
             ' & '.join(header) + r' \\', r'\midrule']
    lines.extend(' & '.join(str(cell) for cell in row) + r' \\' for row in rows)
    lines.extend([r'\bottomrule', r'\end{tabular}', r'\end{table}', ''])
    path.write_text('\n'.join(lines))


def _fmt(value, digits=3):
    return '--' if value is None else f'{value:.{digits}f}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blind-key', type=Path, required=True)
    parser.add_argument('--judge-outputs', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    blind = json.loads(args.blind_key.read_text(encoding='utf-8'))
    checked = validate(args.judge_outputs, blind)
    singles = {path.stem: SingleJudgement.model_validate(load_json(path))
               for path in sorted((args.judge_outputs / 'single').glob('*.json'))
               if path.stem in blind['packs']}
    known_pair_ids = {task_id for pair in blind['pairs'] for task_id in pair_task_ids(pair)}
    pairs = {path.stem: PairJudgement.model_validate(load_json(path))
             for path in sorted((args.judge_outputs / 'pairwise').glob('*.json'))
             if path.stem in known_pair_ids}
    rows, by_condition = aggregate_singles(singles, blind)
    pair_summary = aggregate_pairs(pairs, blind)
    jev = jev_analysis(singles, blind)
    args.out.mkdir(parents=True, exist_ok=True)
    table_rows = [[condition, stats['reports'], _fmt(stats['claim_error_rate']),
                   _fmt(stats['strict_claim_error_rate']), _fmt(stats['quality'], 2),
                   _fmt(stats['critical_error_rate']), _fmt(stats['seed_1_claim_error_rate']),
                   _fmt(stats['seed_2_claim_error_rate']), _fmt(stats['seed_spread'])]
                  for condition, stats in by_condition.items()]
    _tex(args.out / 'summary_main_table.tex', 'A/B/C core ablation', 'tab:main',
         ['Cond', 'N', 'Claim Err', 'Strict Err', 'Quality', 'Critical', 'Seed 1', 'Seed 2', 'Spread'],
         table_rows)
    cost_rows = [
        [condition, *(_fmt(stats[field], 2) for field in
                      ('upstream_cost_cny', 'downstream_cost_cny', 'total_cost_cny')),
         _fmt(stats['section_completeness']),
         '--' if stats['full_section_reports'] is None else
         f"{stats['full_section_reports']}/{stats['section_completeness_reports']}",
         _fmt(stats['specialist_success_rate'])]
        for condition, stats in by_condition.items()
    ]
    _tex(args.out / 'summary_cost_completeness.tex', 'Reference cost (CNY) and coverage by condition',
         'tab:cost-coverage', ['Cond', 'Upstream', 'Downstream', 'Stand-alone', 'Sections', 'All five', 'Specialist'],
         cost_rows)
    external = [[stats['label'], stats['pairs'], stats['alpha_wins'], stats['beta_wins'], stats['ties_agreed'],
                 stats['position_flips'], _fmt(stats['position_consistency'])]
                for stats in pair_summary.values()]
    _tex(args.out / 'summary_external_ref.tex', 'Swap-consistent pairwise outcomes', 'tab:pairs',
         ['Comparison', 'Pairs', 'Alpha', 'Beta', 'Tie', 'Flip', 'Pos. consistency'], external)
    industry = aggregate_industry_tiers(rows)
    if industry:
        industry_rows = [[row['condition'], row['tier'], row['reports'], row['companies'],
                          _fmt(row['claim_error_rate']), _fmt(row['quality'], 2)] for row in industry]
        _tex(args.out / 'summary_industry_2x2.tex', 'Hot versus cold industry tiers', 'tab:tiers',
             ['Cond', 'Tier', 'N', 'Companies', 'Claim Err', 'Quality'], industry_rows)
    (args.out / 'jev_error_analysis.json').write_text(json.dumps(jev, ensure_ascii=False, indent=2) + '\n')
    (args.out / 'summary.json').write_text(json.dumps(
        {'validation': checked, 'reports': rows, 'by_condition': by_condition, 'industry_tiers': industry,
         'pairs': pair_summary, 'jev': {k: v for k, v in jev.items() if k != 'cases'}},
        ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'singles': len(singles), 'pairs': len(pairs), 'conditions': list(by_condition),
                      'position_consistency': checked['position_consistency'],
                      'jev_bypass_false_negative_rate': jev['bypass_false_negative_rate']},
                     ensure_ascii=False, indent=2))
    if checked['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
