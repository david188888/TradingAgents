import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from experiments.course_study.runners.ab_matrix_runner import SimulatedMeteredCaller
from experiments.course_study.runners.rehearsal_budget import RehearsalBudget


def test_unknown_charge_blocks_retry_across_reopen(tmp_path):
    path = tmp_path / 'batch.sqlite'
    def open_budget():
        return RehearsalBudget(path, total_fen=10, per_run_fen=7)

    calls = []
    def interrupted(*args, **kwargs):
        calls.append(1)
        raise KeyboardInterrupt

    def wrapped():
        return SimulatedMeteredCaller(interrupted, open_budget(), 'r', reserve_fen=7, charge_fen=2)

    with pytest.raises(KeyboardInterrupt):
        wrapped()('challenge', {}, phase='main')
    with pytest.raises(ValueError, match='duplicate'):
        wrapped()('challenge', {}, phase='main')
    assert len(calls) == 1
    b = open_budget()
    with pytest.raises(ValueError, match='budget exceeded'):
        b.reserve('r', 'other', 1)
    with pytest.raises(ValueError, match='budget exceeded'):
        b.reserve('r2', 'other', 4)
    with pytest.raises(ValueError, match='invalid settlement'):
        b.settle('r', 'challenge/main', 8)
    b.settle('r', 'challenge/main', 2)
    b.settle('r', 'challenge/main', 2)
    with pytest.raises(ValueError, match='duplicate'):
        b.reserve('r', 'challenge/main', 1)
    b.reserve('r', 'another', 5)
    with pytest.raises(ValueError, match='limits changed'):
        RehearsalBudget(path, total_fen=20, per_run_fen=15)


def test_concurrent_reservations_cannot_both_spend_last_fen(tmp_path):
    b = RehearsalBudget(tmp_path / 'budget', total_fen=1, per_run_fen=1)
    def attempt(run):
        try:
            b.reserve(run, '1', 1)
        except ValueError as exc:
            assert 'budget exceeded' in str(exc)
            return False
        return True
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(attempt, ('A', 'C'))) == 1


def test_bound_budget_requires_existing_ledger_and_rechecks_it_before_reservation(tmp_path):
    path = tmp_path / 'batch.sqlite'
    identity = {'total_fen': 50, 'per_run_fen': 10, 'batch_binding': 'batch-1-rates-1'}
    with pytest.raises(sqlite3.OperationalError):
        RehearsalBudget(path, **identity)
    assert not path.exists()
    b = RehearsalBudget(path, **identity, create=True)
    b.reserve('r1', 'challenge.main', 6)
    with pytest.raises(FileExistsError):
        RehearsalBudget(path, **identity, create=True)
    reopened = RehearsalBudget(path, **identity)
    with pytest.raises(ValueError, match='unresolved charge'):
        reopened.reserve('r2', 'challenge.main', 6, require_settled=True)
    with pytest.raises(ValueError, match='identity changed'):
        RehearsalBudget(path, total_fen=50, per_run_fen=10)
    path.rename(tmp_path / 'original.sqlite')
    with pytest.raises(sqlite3.OperationalError):
        reopened.reserve('r2', 'challenge.main', 6, require_settled=True)
    assert not path.exists()
    RehearsalBudget(path, **{**identity, 'batch_binding': 'different-batch'}, create=True)
    with pytest.raises(ValueError, match='identity changed'):
        reopened.reserve('r2', 'challenge.main', 6, require_settled=True)
