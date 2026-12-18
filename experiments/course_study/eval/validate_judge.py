"""Validate returned judge JSON and report pairwise completeness."""

import argparse
import json
import re
from pathlib import Path

from pydantic import ValidationError

from .schemas import PairJudgement, SingleJudgement, pair_task_ids

_FENCE = re.compile(r'^\s*```(?:json)?\s*|\s*```\s*$', re.I)


def load_json(path: Path):
    text = path.read_text(encoding='utf-8')
    stripped = _FENCE.sub('', text.strip())
    try:
        return json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise ValueError(f'{path}: invalid JSON at line {exc.lineno} column {exc.colno}') from None


def validate(outputs: Path, blind: dict):
    errors, singles, pairs = [], {}, {}
    known_single = set(blind['packs'])
    known_pair = {task_id for item in blind['pairs'] for task_id in pair_task_ids(item)}
    for path in sorted((outputs / 'single').glob('*.json')) if (outputs / 'single').is_dir() else ():
        try:
            value = SingleJudgement.model_validate(load_json(path))
        except (ValueError, ValidationError) as exc:
            errors.append(f'{path}: {exc}')
            continue
        if value.anon_id != path.stem or value.anon_id not in known_single:
            errors.append(f'{path}: anon_id {value.anon_id!r} does not match the blind key or file name')
            continue
        if value.ticker != blind['packs'][value.anon_id]['ticker']:
            errors.append(f'{path}: ticker does not match the blind key')
            continue
        singles[value.anon_id] = value
    for path in sorted((outputs / 'pairwise').glob('*.json')) if (outputs / 'pairwise').is_dir() else ():
        try:
            value = PairJudgement.model_validate(load_json(path))
        except (ValueError, ValidationError) as exc:
            errors.append(f'{path}: {exc}')
            continue
        if value.pair_id != path.stem or value.pair_id not in known_pair:
            errors.append(f'{path}: pair_id {value.pair_id!r} does not match the blind key or file name')
            continue
        pairs[value.pair_id] = value
    consistency = {}
    for item in blind['pairs']:
        forward_id, reverse_id = pair_task_ids(item)
        forward, reverse = pairs.get(forward_id), pairs.get(reverse_id)
        if forward is None or reverse is None:
            continue
        # FWD names the alpha report Alpha; REV names it Beta. Alpha wins only if both agree.
        forward_alpha = forward.overall_winner
        reverse_alpha = {'Alpha': 'Beta', 'Beta': 'Alpha', 'Tie': 'Tie'}[reverse.overall_winner]
        consistency[item['pair_id']] = forward_alpha if forward_alpha == reverse_alpha else 'Tie (position_flip)'
    return {
        'errors': errors,
        'singles_received': len(singles),
        'singles_expected': len(known_single),
        'singles_missing': sorted(known_single - set(singles)),
        'pairs_received': len(pairs),
        'pairs_expected': len(known_pair),
        'pairs_missing': sorted(known_pair - set(pairs)),
        'pair_results': consistency,
        'position_consistency': (sum(value != 'Tie (position_flip)' for value in consistency.values()) / len(consistency)
                                 if consistency else None),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--outputs', type=Path, required=True)
    parser.add_argument('--blind-key', type=Path, required=True)
    args = parser.parse_args()
    result = validate(args.outputs, json.loads(args.blind_key.read_text(encoding='utf-8')))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
