"""V2.8D/18A: durable OFFLINE rehearsal, with no provider client or mutation.

The fake provider is a row in a separate SQLite simulation database. Claim,
compare-and-set, and observation are deliberately separate transactions.
This is not the live execution journal, and no state here grants live consent.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hmac
import os
from pathlib import Path
import sqlite3

from supplier.lifecycle.cj_lab_preparation import (
    LocalPreparation, PreparationError, inspect_preparation,
)

CLAIMED = 'SIM_DISPATCH_CLAIMED_UNCERTAIN'
TARGET = 'SIM_TARGET_OBSERVED'
BASELINE = 'SIM_BASELINE_OBSERVED_NO_RETRY'
DIVERGED = 'SIM_DIVERGENCE_NO_RETRY'
STATES = {CLAIMED, TARGET, BASELINE, DIVERGED}


class SimulationError(ValueError):
    """Sanitized offline rehearsal failure."""


def _guard() -> None:
    if 'SUPPLIER_SYNC_LIVE_WRITES' in os.environ:
        raise SimulationError('Remove the live-write switch before simulation')


def _check_path(path: Path) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise SimulationError('Simulation registry must not be a symlink')
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise SimulationError('Simulation registry must be a separate regular file')


def _preparation(preparation_db: Path, simulation_db: Path) -> LocalPreparation:
    _guard()
    _check_path(simulation_db)
    if preparation_db.resolve() == simulation_db.resolve():
        raise SimulationError('Preparation and simulation databases must be separate')
    try:
        rec = inspect_preparation(preparation_db)
    except PreparationError:
        raise SimulationError('Preparation integrity check failed') from None
    if rec is None:
        raise SimulationError('No saved preparation exists')
    if (rec.review.baseline_available, rec.review.hypothetical_quantity, rec.review.lab_cap) != (0, 5, 5):
        raise SimulationError('Only the reviewed zero-to-five lab scenario is supported')
    return rec


def simulation_consent(rec: LocalPreparation) -> str:
    return f'SIMULATE ONLY {rec.review.sku} 0 TO 5 NO LIVE DISPATCH'


def _bind(rec: LocalPreparation, preparation_id: str, evidence_sha256: str) -> None:
    if (type(preparation_id) is not str or preparation_id != rec.preparation_id
        or type(evidence_sha256) is not str or not hmac.compare_digest(evidence_sha256, rec.evidence_sha256)):
        raise SimulationError('Preparation ID or evidence hash differs from saved record')


@dataclass(frozen=True)
class SimulationState:
    preparation_id: str
    evidence_sha256: str
    state: str
    claimed_at_utc: str
    fake_available: int
    fake_effects_committed: int
    dispatch_claims: int = 1
    shopify_write_authorized: bool = False


@contextmanager
def _transaction(path: Path):
    _guard()
    _check_path(path)
    try:
        with closing(sqlite3.connect(path, isolation_level=None, timeout=5)) as db:
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            try:
                yield db
                db.execute('COMMIT')
            except BaseException:
                if db.in_transaction:
                    db.execute('ROLLBACK')
                raise
    except sqlite3.Error:
        raise SimulationError('Simulation transaction failed; inspect before proceeding') from None


def _schema(db, *, create=False):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if tables - {'cj_lab_simulation'} or (not create and tables != {'cj_lab_simulation'}):
        raise SimulationError('Not an isolated simulation database')
    if create:
        db.execute('''CREATE TABLE IF NOT EXISTS cj_lab_simulation (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            preparation_id TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
            state TEXT NOT NULL, claimed_at_utc TEXT NOT NULL,
            fake_available INTEGER NOT NULL CHECK(fake_available>=0),
            fake_effects_committed INTEGER NOT NULL CHECK(fake_effects_committed IN (0,1)),
            dispatch_claims INTEGER NOT NULL CHECK(dispatch_claims=1))''')
    return 'cj_lab_simulation' in tables


def _read(db, rec: LocalPreparation, *, allow_empty=False) -> SimulationState | None:
    rows = db.execute('''SELECT preparation_id,evidence_sha256,state,claimed_at_utc,
        fake_available,fake_effects_committed,dispatch_claims FROM cj_lab_simulation''').fetchall()
    if not rows:
        if allow_empty:
            return None
        raise SimulationError('Existing simulation registry has no claim; do not recreate')
    if len(rows) != 1:
        raise SimulationError('Unexpected simulation row count')
    s = SimulationState(*rows[0])
    _bind(rec, s.preparation_id, s.evidence_sha256)
    try:
        timestamp = datetime.fromisoformat(s.claimed_at_utc)
        valid_time = timestamp.utcoffset() == timezone.utc.utcoffset(None)
    except (ValueError, TypeError):
        valid_time = False
    if (not valid_time or s.state not in STATES or type(s.fake_available) is not int
        or s.fake_available < 0 or type(s.fake_effects_committed) is not int
        or s.fake_effects_committed not in (0,1) or s.dispatch_claims != 1
        or (s.state == TARGET and s.fake_available != 5)
        or (s.state == BASELINE and s.fake_available != 0)
        or (s.state == DIVERGED and s.fake_available in (0,5))):
        raise SimulationError('Invalid simulation state')
    return s


def inspect_simulation(preparation_db: Path, simulation_db: Path) -> SimulationState | None:
    rec = _preparation(preparation_db, simulation_db)
    if not simulation_db.exists():
        return None
    try:
        with closing(sqlite3.connect(simulation_db.resolve().as_uri()+'?mode=ro', uri=True, timeout=5)) as db:
            db.execute('PRAGMA query_only=ON')
            _schema(db)
            return _read(db, rec)
    except sqlite3.Error:
        raise SimulationError('Simulation registry unreadable') from None


def _claim(path: Path, rec: LocalPreparation) -> tuple[SimulationState, bool]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _transaction(path) as db:
        existed = _schema(db, create=True)
        existing = _read(db, rec, allow_empty=not existed)
        if existing is not None:
            return existing, False
        db.execute('INSERT INTO cj_lab_simulation VALUES(1,?,?,?,?,0,0,1)',
                   (rec.preparation_id, rec.evidence_sha256, CLAIMED, datetime.now(timezone.utc).isoformat()))
        return _read(db, rec), True


def _send_fake_once(path: Path, rec: LocalPreparation) -> None:
    """The only sender: a local SQLite compare-and-set, NEVER a network call."""
    with _transaction(path) as db:
        _schema(db)
        s = _read(db, rec)
        if s is None or s.state != CLAIMED or s.fake_effects_committed != 0:
            raise SimulationError('Fake dispatch is no longer available')
        # The independent fake-provider transaction changes only a zero baseline.
        changed = db.execute('''UPDATE cj_lab_simulation SET fake_available=5,
            fake_effects_committed=1 WHERE singleton=1 AND state=?
            AND fake_available=0 AND fake_effects_committed=0''', (CLAIMED,)).rowcount
        if changed != 1:
            raise SimulationError('Fake provider compare-and-set rejected changed baseline')


def _observe(path: Path, rec: LocalPreparation) -> SimulationState:
    """Independent local readback; terminal observations never allow retry."""
    if not path.exists():
        raise SimulationError('No claimed simulation to recover')
    with _transaction(path) as db:
        _schema(db)
        s = _read(db, rec)
        if s is None:
            raise SimulationError('No claimed simulation to recover')
        if s.state == CLAIMED:
            state = TARGET if s.fake_available == 5 else BASELINE if s.fake_available == 0 else DIVERGED
            db.execute('UPDATE cj_lab_simulation SET state=? WHERE singleton=1 AND state=?', (state, CLAIMED))
        return _read(db, rec)


def run_simulation(*, preparation_db: Path, simulation_db: Path, preparation_id: str,
                   evidence_sha256: str, consent: str) -> tuple[SimulationState, bool]:
    """Replay returns stored state; an uncertain claim is NEVER dispatched again."""
    rec = _preparation(preparation_db, simulation_db)
    _bind(rec, preparation_id, evidence_sha256)
    if type(consent) is not str or consent != simulation_consent(rec):
        raise SimulationError('Exact offline simulation consent required')
    state, claimed = _claim(simulation_db, rec)
    if not claimed:
        return state, False
    try:
        _send_fake_once(simulation_db, rec)
        return _observe(simulation_db, rec), True
    except Exception:
        # Do not repeat even if the fake sender failed before applying anything.
        raise SimulationError('Fake dispatch outcome uncertain; inspect then recover, never resend') from None


def recover_simulation(*, preparation_db: Path, simulation_db: Path,
                       preparation_id: str, evidence_sha256: str) -> SimulationState:
    rec = _preparation(preparation_db, simulation_db)
    _bind(rec, preparation_id, evidence_sha256)
    return _observe(simulation_db, rec)
