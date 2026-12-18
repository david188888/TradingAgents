from tradingagents.research import jev_gate as gate


def test_eligibility_is_scoped_and_thresholds_are_independent(monkeypatch):
    p = gate.Qualification('model-dated', 'vendor', 'context', 126, gate.PROTOCOL, .3, .8, 'validation-v1')
    monkeypatch.setattr(gate, 'QUALIFIED', (p,))
    frozen = gate.freeze_gate('context', 126)
    assert not gate.freeze_gate('context', 30)['profiles']
    assert not gate.freeze_gate('different', 126)['profiles']
    scores = {'evidence_sufficient': .3, 'reasoning_sound': .4, 'conflict_E2': .7}
    meta = {'model': 'model-dated', 'provider': 'vendor'}
    def check(meta=meta, covered=True):
        return gate.evaluate(frozen, meta, scores, dict(scores), cited_covered=covered)
    assert check()[0] == 'jev_clear'
    assert check({**meta, 'model': 'fallback'})[2] == 'unqualified_snapshot'
    assert check({**meta, 'provider': ''})[2] == 'unqualified_snapshot'
    assert check(covered=False)[2] == 'incomplete_evidence'
    scores['conflict_E2'] = .8
    assert check() == ('jev_high_risk', ('E2',), 'qualified_conflict')


def test_study_lock_rejects_stale_or_unqualified_profiles(monkeypatch):
    from dataclasses import asdict

    import pytest
    profile = gate.Qualification('exact-version', 'provider', 'scope', 30, gate.PROTOCOL, .8, .7, 'held-out-v1')
    monkeypatch.setattr(gate, 'QUALIFIED', (profile,))
    digest = gate.profile_digest(asdict(profile))
    assert gate.freeze_gate('scope', 30, digest)['study_digest'] == digest
    with pytest.raises(ValueError, match='exact qualified'):
        gate.freeze_gate('scope', 126, digest)


def test_independent_acceptance_reports_risk_not_just_coverage():
    from dataclasses import asdict

    import pytest

    from experiments.course_study.eval.jev_acceptance import assess

    p = gate.Qualification('dated', 'vendor', 'scope', 30, gate.PROTOCOL, .8, .6, 'fixture')
    row = {'ticker': 'test', 'id': '1', 'label': 'must_review', 'reason': 'title does not prove exercise',
               'scores': {'reasoning_sound': .95, 'evidence_sufficient': .92, 'conflict_E1': .2},
               'model': p.snapshot, 'provider': p.provider, 'context': p.context, 'candidate_limit': 30,
               'protocol': p.protocol, 'cited_covered': True}
    row['question_ids'] = list(row['scores'])
    def run():
        return assess(asdict(p), ['dev'], [row])['pooled']
    assert run()['wrong_among_bypassed'] == 1
    row['scores']['conflict_E1'] = .8
    assert run()['wrong_among_bypassed'] is None
    row['ticker'] = 'dev'
    with pytest.raises(ValueError, match='overlapping'):
        run()
