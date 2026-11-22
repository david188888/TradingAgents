"""Build self-contained judge packs, the blind key and the three-way split."""

import argparse
import csv
import json
import random
from datetime import date
from pathlib import Path

from scripts.summarize_v9_usage import summarize
from tradingagents.agents.schemas._insight import InsightCatalog, InsightReport
from tradingagents.research.numeric_catalog import render_numeric_anchor
from tradingagents.runtime.research_checkpoint import load_checkpoint
from tradingagents.runtime.store import RunStore

from .normalize import normalize_report
from .schemas import EvidenceBundle, NormalizedReport

ROLES = ('operating_quality', 'event_context', 'market_context')
CONDITIONS = ('A', 'B', 'C', 'K', 'CC')
PAIR_RULES = ((('C', 'B'), 'jev_gate'), (('B', 'A'), 'challenge'), (('C', 'CC'), 'external_cc'), (('C', 'K'), 'external_k'))


def _evidence_section(merged: InsightCatalog, cc_evidence: tuple[str, ...] = ()) -> list[str]:
    lines = ['## 基准证据包', '']
    if merged.numbers:
        lines.extend(['### 数字锚点', ''])
        for item in merged.numbers:
            limits = '；局限：' + '，'.join(item.anchor.limitations) if item.anchor.limitations else ''
            lines.append(f'- [{item.ref}] {render_numeric_anchor(item.anchor.model_dump(mode="json"))}{limits}')
        lines.append('')
    if merged.evidence:
        sources = {s.evidence_id: s for s in merged.sources}
        lines.extend(['### 证据卡', ''])
        for card in merged.evidence:
            names = '，'.join(sorted({sources[s].source_name for s in card.source_ids if s in sources}))
            limits = '；局限：' + '，'.join(card.limitations) if card.limitations else ''
            lines.append(f'- [{card.ref}] {card.text}' + (f'（来源：{names}）' if names else '') + limits)
        lines.append('')
    if merged.sources:
        lines.extend(['### 来源全文', ''])
        for source in merged.sources:
            stamp = f'，发布：{source.published_at.date()}' if source.published_at else ''
            lines.extend([f'#### {source.source_name}{stamp}', '', f'来源标识：{source.evidence_id}。'])
            if source.public_url:
                lines.append(f'链接：{source.public_url}')
            if source.content:
                lines.extend(['', source.content.text.strip()])
            if source.limitations:
                lines.append('来源局限：' + '，'.join(source.limitations))
            lines.append('')
    for saved in cc_evidence:
        if saved and saved.strip():
            lines.extend(['### 报告自行采集并存档的证据', '', saved.strip(), ''])
    return lines


def build_pack(record: dict, report: NormalizedReport, evidence: EvidenceBundle) -> str:
    head = [
        f'# 评测任务包 {record["anon_id"]}', '',
        f'- 匿名编号：{record["anon_id"]}',
        f'- 研究标的：{report.company_name}（{report.ticker}）',
        f'- 研究截止日：{report.cutoff_date}',
        '', '本任务包包含基准证据包与一份匿名研报。工作量较大，请一次性给出完整 JSON。', '',
    ]
    body = [*head, *_evidence_section(evidence.merged, (evidence.cc_evidence,)), '## 待评匿名研报', '']
    body.extend(report.markdown().splitlines())
    return '\n'.join(body).rstrip() + '\n'


def load_reports(registry: dict):
    loaded = {}
    for entry in registry['reports']:
        if entry['condition'] not in CONDITIONS or type(entry['seed']) is not int:
            raise ValueError(f'bad registry entry: {entry}')
        if entry['source_type'] == 'tradingagents':
            native = InsightReport.model_validate_json(Path(entry['report']).read_text(encoding='utf-8'))
            report = normalize_report('tradingagents', native, anon_id='RPT-000',
                                      company_name=entry.get('company_name') or entry['ticker'])
            evidence = EvidenceBundle(merged=native.catalogs['review'])
            native_report = native
        else:
            source = Path(entry['report']).read_text(encoding='utf-8')
            report = normalize_report('claude_code', source, anon_id='RPT-000',
                                      company_name=entry['company_name'], ticker=entry['ticker'],
                                      cutoff_date=date.fromisoformat(entry['cutoff_date']))
            evidence = EvidenceBundle(merged=InsightCatalog.model_validate_json(Path(entry['merged']).read_text()),
                                      cc_evidence=Path(entry['cc_evidence']).read_text(encoding='utf-8'))
            native_report = None
        key = (entry['ticker'], entry['seed'], entry['condition'])
        if key in loaded:
            raise ValueError(f'duplicate report for {key}')
        loaded[key] = {'entry': entry, 'report': report, 'evidence': evidence, 'native': native_report}
    return loaded


def report_cost(entry: dict, rates: dict) -> dict:
    """Read committed telemetry only; missing usage stays unknown, never zero."""
    store = RunStore(Path(entry['run_store']))
    report = InsightReport.model_validate_json(Path(entry['report']).read_text(encoding='utf-8'))
    checkpoint = load_checkpoint(store, report.run_id)
    if checkpoint is None:
        raise ValueError(f'no committed checkpoint for {report.run_id}')
    parent_id = (checkpoint.get('experiment_lineage') or {}).get('parent_run_id')
    parent = load_checkpoint(store, parent_id) if parent_id else None
    split = summarize(checkpoint, rates, parent_checkpoint=parent)['cost_split']
    return {key: (float(value) if value is not None else None)
            for key, value in split.items() if key != 'own_cost_complete'}


def build(registry: dict, out: Path, *, members: int = 3, shuffle_seed: int = 20261122, rates=None):
    out.mkdir(parents=True, exist_ok=True)
    loaded = load_reports(registry)
    order = sorted(loaded)
    random.Random(shuffle_seed).shuffle(order)
    blinded = {}
    for index, key in enumerate(order, 1):
        item = loaded[key]
        anon = f'RPT-{index:03d}'
        record = {
            'anon_id': anon, **{k: item['entry'][k] for k in
                                ('ticker', 'seed', 'condition', 'source_type') if k in item['entry']},
        }
        for field in ('industry', 'tier', 'report', 'merged', 'cc_evidence', 'run_store', 'total_cost_cny'):
            if field in item['entry']:
                record[field] = item['entry'][field]
        if rates and item['entry']['source_type'] == 'tradingagents' and 'run_store' in item['entry']:
            record.update(report_cost(item['entry'], rates))
        blinded[anon] = record
        item['record'] = record
    pairs, pair_index = [], 0
    for alpha_condition, beta_condition in (rule for rule, _ in PAIR_RULES):
        for key in sorted(loaded):
            ticker, seed, condition = key
            if condition != alpha_condition:
                continue
            beta = next((k for k in loaded if k[0] == ticker and k[1] == seed and k[2] == beta_condition), None)
            if beta is None:
                continue
            alpha, beta = loaded[key], loaded[beta]
            if alpha['record']['source_type'] != beta['record']['source_type'] and alpha_condition != 'C':
                continue
            if alpha['evidence'].merged is None or beta['evidence'].merged is None:
                # The shared official snapshot must exist for an honest external comparison.
                continue
            pair_index += 1
            pair_id = f'PAIR-{pair_index:03d}'
            pairs.append({'pair_id': pair_id, 'ticker': ticker, 'seed': seed,
                          'alpha': {'condition': alpha_condition, 'anon_id': alpha['record']['anon_id']},
                          'beta': {'condition': beta_condition, 'anon_id': beta['record']['anon_id']},
                          'reason': dict(PAIR_RULES)[(alpha_condition, beta_condition)]})
            for direction, forward, reverse in (('FWD', alpha, beta), ('REV', beta, alpha)):
                side = {'FWD': 'fwd', 'REV': 'rev'}[direction]
                (out / f'tmp-{pair_id}-{side}').write_text(build_pair_pack(pair_id, direction, forward, reverse))
    tasks = []
    for anon, record in blinded.items():
        item = loaded[(record['ticker'], record['seed'], record['condition'])]
        text = build_pack(record, item['report'], item['evidence'])
        tasks.append({'task_id': anon, 'kind': 'single', 'ticker': record['ticker'],
                      'condition_seed': f'{record["condition"]}/s{record["seed"]}', 'text': text})
    for pair in pairs:
        for direction in ('FWD', 'REV'):
            side = 'fwd' if direction == 'FWD' else 'rev'
            path = out / f'tmp-{pair["pair_id"]}-{side}'
            tasks.append({'task_id': f'{pair["pair_id"]}-{direction}', 'kind': 'pairwise',
                          'pair_id': pair['pair_id'], 'ticker': pair['ticker'],
                          'condition_seed': f'{pair["reason"]}:{pair["alpha"]["condition"]}v{pair["beta"]["condition"]}',
                          'text': path.read_text()})
            path.unlink()
    for member in range(1, members + 1):
        (out / f'member_{member}').mkdir(parents=True, exist_ok=True)
    assigned = {}
    singles_done, pair_index_seen = 0, {}
    for task in tasks:
        if task['kind'] == 'single':
            member = singles_done % members + 1
            singles_done += 1
        else:
            # FWD and REV of one pair always land with different members.
            base = pair_index_seen.setdefault(task['pair_id'], len(pair_index_seen)) % members
            member = (base + (0 if task['task_id'].endswith('FWD') else 1)) % members + 1
        target = out / f'member_{member}' / ('single' if task['kind'] == 'single' else 'pairwise')
        target.mkdir(parents=True, exist_ok=True)
        (target / f'{task["task_id"]}.md').write_text(task['text'])
        assigned[task['task_id']] = member
    for member in range(1, members + 1):
        with (out / f'member_{member}' / 'checklist.csv').open('w', newline='', encoding='utf-8') as handle:
            writer = csv.writer(handle)
            writer.writerow(['task_id', 'kind', '需要上传的文件', '回收 JSON 路径', '完成'])
            for task in tasks:
                if assigned[task['task_id']] != member:
                    continue
                folder = 'single' if task['kind'] == 'single' else 'pairwise'
                writer.writerow([task['task_id'], task['kind'], f'{folder}/{task["task_id"]}.md',
                                 f'raw_judge_outputs/{folder}/{task["task_id"]}.json', ''])
    blind = {'packs': blinded, 'pairs': pairs,
             'notes': 'Do not upload or share this file. It is the only identity map.'}
    (out / 'blind_key.json').write_text(json.dumps(blind, ensure_ascii=False, indent=2) + '\n')
    return {'reports': len(blinded), 'pairs': len(pairs), 'tasks': len(tasks), 'members': members}


def build_pair_pack(pair_id: str, direction: str, alpha: dict, beta: dict) -> str:
    if {alpha['record']['ticker'], beta['record']['ticker']} != {alpha['report'].ticker}:
        raise ValueError('pair reports must share one ticker')
    if alpha['report'].cutoff_date != beta['report'].cutoff_date:
        raise ValueError('pair reports must share one cutoff')
    if alpha['record']['seed'] != beta['record']['seed']:
        raise ValueError('pair reports must share one seed')
    lines = [
        f'# 配对评测任务包 {pair_id}-{direction}', '',
        f'- 匿名配对：{pair_id}', f'- 研究标的：{alpha["report"].company_name}（{alpha["report"].ticker}）',
        f'- 研究截止日：{alpha["report"].cutoff_date}', '',
        '本任务包包含同一公司在同一截止日的基准证据包，以及两份匿名报告 Report Alpha 与 Report Beta。', '',
        *_evidence_section(alpha['evidence'].merged,
                            (alpha['evidence'].cc_evidence or '', beta['evidence'].cc_evidence or '')),
        '## Report Alpha', '', alpha['report'].markdown(), '## Report Beta', '', beta['report'].markdown(),
    ]
    return '\n'.join(lines).rstrip() + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registry', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--members', type=int, default=3)
    parser.add_argument('--seed', type=int, default=20261122)
    parser.add_argument('--rates', type=Path, help='Rate scenario; enables cost telemetry per report')
    args = parser.parse_args()
    if not 1 <= args.members <= 3:
        parser.error('--members must be 1-3')
    if (args.out / 'blind_key.json').exists():
        parser.error('refusing to overwrite an existing blind key')
    args.out.mkdir(parents=True, exist_ok=True)
    rates = json.loads(args.rates.read_text(encoding='utf-8')) if args.rates else None
    print(json.dumps(build(json.loads(args.registry.read_text(encoding='utf-8')), args.out,
                           members=args.members, shuffle_seed=args.seed, rates=rates),
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
