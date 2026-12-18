"""Evaluate a previously selected rule on adjudicated, company-disjoint acceptance cases."""
import argparse
import json
from dataclasses import asdict
from pathlib import Path

from tradingagents.research.jev_gate import PROTOCOL, Qualification, evaluate, profile_digest


def assess(profile, development_companies, cases):
    p = Qualification(**profile)
    if p.protocol != PROTOCOL or not development_companies or not cases:
        raise ValueError('current protocol, development companies and held-out cases required')
    seen = set()
    per_company = {}
    for row in cases:
        company, iid = row['ticker'], row['id']
        if not company or not iid or company in development_companies or (company, iid) in seen:
            raise ValueError('missing, overlapping or repeated acceptance case')
        seen.add((company, iid))
        if (row['model'], row['provider'], row['context'], row['candidate_limit'], row['protocol']) != (
                p.snapshot, p.provider, p.context, p.candidate_limit, p.protocol):
            raise ValueError('case outside profile scope')
        if row['label'] not in {'may_skip', 'must_review'} or not row['reason'].strip():
            raise ValueError('independent adjudicated label and rationale required')
        scores, keys = row['scores'], set(row['question_ids'])
        if (not any(k.startswith('conflict_') for k in keys) or
                not {'evidence_sufficient', 'reasoning_sound'} <= keys or
                any(type(x) not in (int, float) or not 0 <= x <= 1 for x in scores.values()) or
                type(row['cited_covered']) is not bool):
            raise ValueError('invalid acceptance input')
        outcome = evaluate({'profiles': [asdict(p)]}, row, scores, dict.fromkeys(keys),
                           cited_covered=row['cited_covered'])[0]
        clear = outcome == 'jev_clear'
        counts = per_company.setdefault(company, [0, 0, 0])
        counts[0] += 1
        counts[1] += clear
        counts[2] += clear and row['label'] == 'must_review'
    def metrics(n, clear, wrong):
        return {'cases': n, 'bypassed': clear, 'wrong_bypasses': wrong, 'coverage': clear/n,
                'wrong_among_bypassed': wrong/clear if clear else None}
    return {'profile_sha256': profile_digest(profile), 'companies': {k: metrics(*v) for k, v in per_company.items()},
            'pooled': metrics(*map(sum, zip(*per_company.values(), strict=False)))}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    data = json.loads(parser.parse_args().input.read_text())
    print(json.dumps(assess(**data), ensure_ascii=False, indent=2))
