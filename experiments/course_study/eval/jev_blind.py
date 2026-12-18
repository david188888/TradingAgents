"""Build reviewer input from an upstream freeze, never from a scored/revised report."""
import argparse
import json
from pathlib import Path

from tradingagents.agents.schemas._insight import FrozenInitialInsights
from tradingagents.research.insights import project_insight_text


def blind_packet(frozen):
    catalog = frozen.merged
    rows = []
    for item in frozen.insights:
        if item.status != 'accepted' or item.insight_id in frozen.superseded_ids:
            continue
        text = project_insight_text(item, frozen.catalog_history[item.catalog_id], catalog)
        rows.append({'id': item.insight_id, **{k: text[k] for k in ('claim', 'reasoning', 'limitations')},
                     'cited_cards': [c.ref for c in catalog.evidence if c.fact_id in item.fact_ids],
                     'label': None, 'reason': '', 'evidence_refs': []})
    return {'ticker': frozen.ticker, 'cutoff': str(frozen.analysis_date), 'items': rows,
            'evidence_catalog': catalog.model_dump(mode='json')}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('initial', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    packet = blind_packet(FrozenInitialInsights.model_validate_json(args.initial.read_bytes()))
    with args.output.open('x', encoding='utf-8') as handle:
        json.dump(packet, handle, ensure_ascii=False, indent=2)
