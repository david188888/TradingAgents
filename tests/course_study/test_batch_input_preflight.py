import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from experiments.course_study.runners import run_experiment_matrix as matrix
from tradingagents.research.evidence_freeze import CapabilityStatus, FrozenEvidenceDraft

CUTOFF = '2026-11-30'
NAMES = ('security_identity', 'fundamentals', 'event_coverage', 'price_history')


@pytest.fixture
def manifest():
    path = Path(__file__).resolve().parents[2] / 'experiments' / 'course_study' / 'manifest.draft.json'
    return json.loads(path.read_bytes())


@pytest.fixture
def capture_builder(tmp_path, monkeypatch):
    def project(saved):
        draft = FrozenEvidenceDraft.model_validate(saved['draft'])
        return draft, SimpleNamespace(evidence=[SimpleNamespace(
            evidence_id=row['evidence_id'], availability=row['availability'], content=True) for row in draft.evidence],
            limitations=tuple(saved.get('limitations', ())))

    def market(draft, _record):
        ok = draft.status_of('price_history') is CapabilityStatus.QUALIFIED
        return {'checks': {'qualified_price': ok}, 'blockers': [] if ok else ['price_history.admitted']}

    monkeypatch.setattr(matrix, 'project_market_capture', project)
    monkeypatch.setattr(matrix, 'market_preflight_projection', market)

    def write(ticker, issue=None):
        folder = tmp_path / ticker
        folder.mkdir()
        stamp = f'{CUTOFF}T16:40:06+08:00'
        run_id = f'capture-{ticker}'
        rows = [{'capability': name, 'evidence_id': f'e.{name}', 'availability': 'available',
                 'captured_at': stamp} for name in NAMES]
        caps = [{'capability': name, 'status': 'qualified', 'reason': 'fixture'} for name in NAMES]
        if issue == 'future_capture':
            rows[0]['captured_at'] = '2026-12-01T01:00:00+08:00'
        if issue == 'missing_fundamentals':
            rows[1]['availability'] = 'unavailable'
        if issue == 'no_events':
            caps[2]['status'] = 'covered_no_matching'
            rows.pop(2)
        if issue == 'stale_price':
            caps[3].update(status='unavailable', degradations=['stale'])
        blob = {'draft': {'run_id': run_id, 'ticker': '002130.SZ' if issue == 'wrong_ticker' else ticker,
                          'cutoff': CUTOFF, 'capabilities': caps, 'evidence': rows},
                'context': {row['evidence_id']: {} for row in rows}}
        if issue == 'unqualified_identity':
            blob['limitations'] = ['security_identity_unqualified']
        raw = json.dumps(blob).encode()
        (folder / 'captured.json').write_bytes(raw)
        receipt = {'run_id': run_id, 'ticker': ticker, 'cutoff': CUTOFF, 'last_session': CUTOFF,
                   'current_session': CUTOFF, 'cutoff_session_confirmed': True, 'model_calls': 0,
                   'paid_source_calls': 0, 'capture_sha256': sha256(raw).hexdigest(),
                   'started_at': f'{CUTOFF}T08:40:00Z', 'ended_at': f'{CUTOFF}T16:40:10+08:00'}
        if issue == 'no_events':
            receipt['collection_error_type'] = 'OptionalPDFError'
        if issue == 'paid':
            receipt['paid_source_calls'] = 1
        if issue == 'before_close':
            receipt['started_at'] = f'{CUTOFF}T14:55:00+08:00'
        (folder / 'preflight.json').write_text(json.dumps(receipt))
        if issue == 'tamper':
            (folder / 'captured.json').write_bytes(raw + b'\n')

    return write


def test_batch_admission_checks_all_companies_and_does_not_lock(manifest, tmp_path, capture_builder):
    tickers = [company['ticker'] for company in manifest['companies']]
    for ticker in tickers[:-1]:
        capture_builder(ticker, 'no_events' if ticker == tickers[0] else None)
    pending = matrix.batch_input_preflight(manifest, tmp_path, CUTOFF)
    assert (pending['admitted'], pending['checked'], pending['all_core_inputs_admitted']) == (7, 8, False)
    assert pending['companies'][tickers[-1]]['blockers'] == ['archive.missing']
    capture_builder(tickers[-1])
    result = matrix.batch_input_preflight(manifest, tmp_path, CUTOFF)
    assert (result['admitted'], result['checked'], result['all_core_inputs_admitted']) == (8, 8, True)
    proof = result['companies'][tickers[0]]
    assert proof['collection_error_type'] == 'OptionalPDFError'
    assert proof['coverage']['event_coverage'] == 'covered_no_matching'
    assert len(proof['capture_sha256']) == len(proof['receipt_sha256']) == 64
    assert not result['dispatch_supported'] and manifest['cutoff_date'] is None


@pytest.mark.parametrize(('issue', 'blocker'), [
    ('tamper', 'archive.invalid'), ('wrong_ticker', 'archive.invalid'), ('future_capture', 'archive.invalid'),
    ('paid', 'archive.invalid'), ('before_close', 'archive.invalid'), ('stale_price', 'price_history.admitted'),
    ('missing_fundamentals', 'fundamentals.core_coverage'),
    ('unqualified_identity', 'security_identity.core_coverage'),
])
def test_batch_admission_blocks_bad_archive(manifest, tmp_path, capture_builder, issue, blocker):
    ticker = manifest['companies'][0]['ticker']
    capture_builder(ticker, issue)
    result = matrix.batch_input_preflight(manifest, tmp_path, CUTOFF)
    assert not result['all_core_inputs_admitted'] and result['admitted'] == 0
    assert result['companies'][ticker]['blockers'] == [blocker]


def test_batch_admission_cannot_override_candidate_date(manifest, tmp_path):
    manifest['cutoff_date'] = '2026-11-27'
    with pytest.raises(ValueError, match='consistent with the draft'):
        matrix.batch_input_preflight(manifest, tmp_path, CUTOFF)


@pytest.mark.parametrize('ticker', ('002130.SZ', '300750.SZ'))
def test_development_companies_are_not_held_out(manifest, ticker):
    manifest['companies'][0]['ticker'] = ticker
    with pytest.raises(ValueError, match='excluding the development tickers'):
        matrix.plan_abc(manifest)
