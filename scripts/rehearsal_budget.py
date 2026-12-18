"""Persistent integer-fen reservation ledger; callers supply the pricing policy."""

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


def _fen(n):
    if type(n) is not int or not 0 <= n <= 2**63 - 1:
        raise ValueError('expected nonnegative integer fen')
    return n


class RehearsalBudget:
    def __init__(self, path, *, total_fen, per_run_fen, batch_binding=None, create=False):
        """A bound batch keeps its unique ledger identity in a separate durable registry.

        `create=True` is for first allocation only. A bound resume never creates nor
        initializes a database, even if it disappears between dispatches.
        """
        if (batch_binding is not None and (not isinstance(batch_binding, str) or not batch_binding.strip())) or (
            create and batch_binding is None
        ):
            raise ValueError('missing batch ledger identity')
        self.path = Path(path).absolute()
        self._binding = batch_binding
        self._limits = (_fen(total_fen), _fen(per_run_fen))
        if create:
            os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        initialize = create or batch_binding is None
        with self._transaction(initialize=initialize) as db:
            if initialize:
                db.execute('CREATE TABLE IF NOT EXISTS limits (id INTEGER PRIMARY KEY, batch INTEGER, per_run INTEGER)')
                db.execute('INSERT OR IGNORE INTO limits VALUES (1,?,?)', self._limits)
                db.execute('CREATE TABLE IF NOT EXISTS calls (run TEXT NOT NULL, call TEXT NOT NULL, max_fen INTEGER NOT NULL, '
                           'actual_fen INTEGER, PRIMARY KEY(run,call))')
                if create:
                    db.execute('CREATE TABLE binding (id INTEGER PRIMARY KEY, value TEXT NOT NULL)')
                    db.execute('INSERT INTO binding VALUES (1,?)', (batch_binding,))
            self._check_identity(db)

    def _check_identity(self, db):
        has_binding = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='binding'").fetchone()
        if (self._binding is not None) != bool(has_binding) or (
            has_binding and db.execute('SELECT value FROM binding WHERE id=1').fetchone() != (self._binding,)
        ):
            raise ValueError('batch ledger identity changed')
        if db.execute('SELECT batch,per_run FROM limits WHERE id=1').fetchone() != self._limits:
            raise ValueError('batch limits changed')

    @contextmanager
    def _transaction(self, *, initialize=False):
        # SQLite's default create-if-missing is unsafe after the batch starts.
        location = self.path.as_uri() + ('?mode=rwc' if initialize and self._binding is None else '?mode=rw')
        with closing(sqlite3.connect(location, uri=True, timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if not initialize:
                self._check_identity(db)
            yield db

    def reserve(self, run_id, call_id, max_fen, *, require_settled=False):
        _fen(max_fen)
        if not all(isinstance(key, str) and key.strip() for key in (run_id, call_id)):
            raise ValueError('missing logical dispatch key')
        with self._transaction() as db:
            if db.execute('SELECT 1 FROM calls WHERE run=? AND call=?', (run_id, call_id)).fetchone():
                raise ValueError('duplicate dispatch: already reserved or settled')
            if require_settled and db.execute('SELECT 1 FROM calls WHERE actual_fen IS NULL LIMIT 1').fetchone():
                raise ValueError('batch has an unresolved charge')
            batch, per_run = db.execute('SELECT batch,per_run FROM limits WHERE id=1').fetchone()
            used, own = db.execute('SELECT COALESCE(SUM(COALESCE(actual_fen,max_fen)),0), '
                                   'COALESCE(SUM(CASE WHEN run=? THEN COALESCE(actual_fen,max_fen) END),0) FROM calls',
                                   (run_id,)).fetchone()
            if used + max_fen > batch or own + max_fen > per_run:
                raise ValueError('budget exceeded before dispatch')
            db.execute('INSERT INTO calls VALUES (?,?,?,NULL)', (run_id, call_id, max_fen))

    def settle(self, run_id, call_id, actual_fen):
        _fen(actual_fen)
        with self._transaction() as db:
            row = db.execute('SELECT max_fen,actual_fen FROM calls WHERE run=? AND call=?', (run_id, call_id)).fetchone()
            if row is None or actual_fen > row[0] or row[1] not in (None, actual_fen):
                raise ValueError('invalid settlement')
            db.execute('UPDATE calls SET actual_fen=? WHERE run=? AND call=?', (actual_fen, run_id, call_id))

    def entries(self):
        with self._transaction() as db:
            return db.execute('SELECT run,call,max_fen,actual_fen FROM calls ORDER BY rowid').fetchall()
