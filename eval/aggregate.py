"""Rebuild paper metrics and tables from saved judge outputs."""

import argparse
import json
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from tradingagents.agents.schemas._insight import InsightReport
from tradingagents.runtime.research_checkpoint import load_checkpoint
from tradingagents.runtime.store import RunStore

from .schemas import DIMENSIONS, WEIGHTS, PairJudgement, SingleJudgement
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


def _spread(values):
    return abs(values[0] - values[1]) if len(values) == 2 else None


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
                     'downstream_cost_cny': record.get('downstream_cost_cny')})
    by_condition = {}
    for condition in sorted({row['condition'] for row in rows}):
        subset = [row for row in rows if row['condition'] == condition]
        companies = defaultdict(list)
        for row in subset:
            companies[row['ticker']].append(row)
        company_error = {ticker: _mean([r['claim_error_rate'] for r in items]) for ticker, items in companies.items()}
        spreads = [_spread([r['claim_error_rate'] for r in sorted(items, key=lambda r: r['seed'])])
                   for items in companies.values()]
        by_condition[condition] = {
            'reports': len(subset), 'companies': len(companies),
            'claim_error_rate': _mean(list(company_error.values())),
            'strict_claim_error_rate': _mean([_mean([r['strict_claim_error_rate'] for r in items])
                                              for items in companies.values()]),
            'quality': _mean([_mean([r['quality'] for r in items]) for items in companies.values()]),
            'critical_error_rate': _mean([_mean([float(r['critical']) for r in items]) for items in companies.values()]),
            'seed_spread': _mean([value for value in spreads if value is not None]),
            'total_cost_cny': sum(row['cost_cny'] or 0 for row in subset) if subset else None,
        }
        by_condition[condition]['dimension_means'] = _dimension_means(subset, judgements)
    return rows, by_condition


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
        forward, reverse = pairs.get(f'{item["pair_id"]}-FWD'), pairs.get(f'{item["pair_id"]}-REV')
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
        merged = native.catalogs['review']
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
    pairs = {path.stem: PairJudgement.model_validate(load_json(path))
             for path in sorted((args.judge_outputs / 'pairwise').glob('*.json'))
             if path.stem in {f'{p["pair_id"]}-{s}' for p in blind['pairs'] for s in ('FWD', 'REV')}}
    rows, by_condition = aggregate_singles(singles, blind)
    pair_summary = aggregate_pairs(pairs, blind)
    jev = jev_analysis(singles, blind)
    args.out.mkdir(parents=True, exist_ok=True)
    table_rows = [[condition, stats['reports'], _fmt(stats['claim_error_rate']),
                   _fmt(stats['strict_claim_error_rate']), _fmt(stats['quality'], 2),
                   _fmt(stats['critical_error_rate']), _fmt(stats['seed_spread']),
                   '--' if stats['total_cost_cny'] is None else f"{stats['total_cost_cny']:.2f}"]
                  for condition, stats in by_condition.items()]
    _tex(args.out / 'summary_main_table.tex', 'A/B/C core ablation', 'tab:main',
         ['Cond', 'N', 'Claim Err', 'Strict Err', 'Quality', 'Critical', 'Seed spread', 'Cost CNY'], table_rows)
    external = [[stats['label'], stats['pairs'], stats['alpha_wins'], stats['beta_wins'], stats['ties_agreed'],
                 stats['position_flips'], _fmt(stats['position_consistency'])]
                for stats in pair_summary.values()]
    _tex(args.out / 'summary_external_ref.tex', 'Swap-consistent pairwise outcomes', 'tab:pairs',
         ['Comparison', 'Pairs', 'Alpha', 'Beta', 'Tie', 'Flip', 'Pos. consistency'], external)
    industry_rows = []
    for condition in sorted({row['condition'] for row in rows}):
        for tier in ('hot', 'cold'):
            subset = [row for row in rows if row['condition'] == condition and row['tier'] == tier]
            if subset:
                industry_rows.append([condition, tier, len(subset), _fmt(_mean([r['claim_error_rate'] for r in subset])),
                                      _fmt(_mean([r['quality'] for r in subset]), 2)])
    if industry_rows:
        _tex(args.out / 'summary_industry_2x2.tex', 'Hot versus cold industry tiers', 'tab:tiers',
             ['Cond', 'Tier', 'N', 'Claim Err', 'Quality'], industry_rows)
    (args.out / 'jev_error_analysis.json').write_text(json.dumps(jev, ensure_ascii=False, indent=2) + '\n')
    (args.out / 'summary.json').write_text(json.dumps(
        {'validation': checked, 'reports': rows, 'by_condition': by_condition,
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
