"""Durable local consent for a pinned lab scenario. Never a mutation request."""
from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3
from uuid import UUID, uuid4

from supplier.lifecycle.cj_bounded_test_plan import MAX_RETRIEVAL_AGE
from supplier.policies.cj_stock_eligibility import CJStockReviewPolicy
from supplier.lifecycle.cj_lab_location_review import (
    LabLocationReview, SHOP, DOMAIN, PRODUCT, VARIANT, ITEM, LOCATION, SKU, PID, VID,
)

KIND = 'CJ_PINNED_LAB_PREPARATION_V1'
STATE = 'LOCAL_PREPARATION_RECORDED_NOT_SENT'
_SHA = re.compile(r'[0-9a-f]{64}\Z')


class PreparationError(ValueError):
    """Safe local preparation failure."""


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode('utf-8')).hexdigest()


def validate_review(r: LabLocationReview) -> None:
    if type(r) is not LabLocationReview:
        raise PreparationError('Expected pinned location review')
    if (r.purpose, r.shop_id, r.shop_domain, r.product_id, r.variant_id,
        r.inventory_item_id, r.location_id, r.sku, r.cj_pid, r.cj_vid,
        r.origin, r.destination, r.area_id) != (
        'LAB_ONLY_LOCATION_REVIEW_V1', SHOP, DOMAIN, PRODUCT, VARIANT, ITEM,
        LOCATION, SKU, PID, VID, 'US', 'US', '2'):
        raise PreparationError('Review is outside the pinned lab scope')
    if any(v is not False for v in (r.inventory_authority_verified,
        r.supplier_source_timestamp_verified, r.fulfillment_guaranteed,
        r.shopify_target_generated, r.shopify_write_authorized)):
        raise PreparationError('Unexpected authority or execution claim')
    policy = CJStockReviewPolicy(destination_country="US", review_origin_countries=("US",))
    ints = (r.v1_sync_run, r.baseline_available, r.managed_observed,
            r.review_quantity, r.hypothetical_quantity, r.lab_cap)
    if (any(type(n) is not int for n in ints) or r.v1_sync_run < 1
        or r.baseline_available != 0 or not 1 <= r.lab_cap <= 5
        or r.managed_observed <= policy.buffer_units
        or r.review_quantity != min(policy.max_preview_units, r.managed_observed - policy.buffer_units)
        or r.hypothetical_quantity != min(r.review_quantity, r.lab_cap)
        or not 1 <= r.hypothetical_quantity <= 5):
        raise PreparationError('Invalid quantity or baseline')
    if type(r.mapping_sha256) is not str or not _SHA.fullmatch(r.mapping_sha256):
        raise PreparationError('Invalid mapping evidence')
    if (type(r.shipping_methods) is not tuple or not r.shipping_methods
        or any(type(s) is not str or not s.strip() for s in r.shipping_methods)
        or tuple(sorted(set(r.shipping_methods))) != r.shipping_methods):
        raise PreparationError('Invalid shipping evidence')


def consent_phrase(r: LabLocationReview) -> str:
    validate_review(r)
    return f'PREPARE LAB ONLY {SKU} {r.baseline_available} TO {r.hypothetical_quantity} NO DISPATCH'


@dataclass(frozen=True)
class LocalPreparation:
    preparation_id: str
    review: LabLocationReview
    review_sha256: str
    recorded_at_utc: str
    cj_retrieved_at_utc: str
    consent: str
    kind: str = KIND
    state: str = STATE
    shopify_write_authorized: bool = False

    @property
    def evidence_sha256(self):
        return _digest(asdict(self))


def _validate_retrieval(captured: datetime, now: datetime) -> None:
    if (not isinstance(captured, datetime) or captured.tzinfo is None
        or captured.utcoffset() is None or now.tzinfo is None or now.utcoffset() is None
        or not -timedelta(seconds=30) <= now - captured <= MAX_RETRIEVAL_AGE):
        raise PreparationError('Fresh CJ retrieval required; not a supplier source timestamp')


def _safe_path(path: Path) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise PreparationError('Registry path must not be a symlink')
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise PreparationError('Registry must be a separate regular file')


def _decode(row) -> LocalPreparation:
    try:
        payload, digest = row
        data = json.loads(payload)
        r = data.pop('review')
        r['shipping_methods'] = tuple(r['shipping_methods'])
        rec = LocalPreparation(review=LabLocationReview(**r), **data)
        validate_review(rec.review)
        uid = UUID(rec.preparation_id)
        time = datetime.fromisoformat(rec.recorded_at_utc)
        _validate_retrieval(datetime.fromisoformat(rec.cj_retrieved_at_utc), time)
        if (uid.version != 4 or str(uid) != rec.preparation_id or time.utcoffset() != timezone.utc.utcoffset(None)
            or rec.kind != KIND or rec.state != STATE or rec.shopify_write_authorized is not False
            or rec.review_sha256 != rec.review.review_sha256 or rec.consent != consent_phrase(rec.review)
            or _canonical(asdict(rec)) != payload or not hmac.compare_digest(rec.evidence_sha256, digest)):
            raise ValueError('invalid record')
        return rec
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        raise PreparationError('Local preparation integrity check failed') from None


def _load(db):
    rows = db.execute('SELECT evidence_json,evidence_sha256 FROM cj_lab_preparation').fetchall()
    if len(rows) > 1:
        raise PreparationError('More than one pinned preparation exists')
    return _decode(rows[0]) if rows else None


def inspect_preparation(path: Path) -> LocalPreparation | None:
    path = Path(path)
    _safe_path(path)
    if not path.exists():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
            db.execute('PRAGMA query_only=ON')
            return _load(db)
    except sqlite3.Error:
        raise PreparationError('Local preparation registry unreadable') from None


def record_preparation(*, path: Path, review: LabLocationReview, approved_sha256: str,
                       consent: str, captured_at_utc: datetime) -> tuple[LocalPreparation, bool]:
    """CLI obtains a fresh review first. Exact replay is a no-op, conflict blocks."""
    validate_review(review)
    _validate_retrieval(captured_at_utc, datetime.now(timezone.utc))
    if (type(approved_sha256) is not str or not _SHA.fullmatch(approved_sha256)
        or not hmac.compare_digest(approved_sha256, review.review_sha256)):
        raise PreparationError('Approved fingerprint differs from fresh review')
    if type(consent) is not str or consent != consent_phrase(review):
        raise PreparationError('Exact local preparation consent required')
    path = Path(path)
    _safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(path, isolation_level=None, timeout=5)) as db:
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            try:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if tables - {'cj_lab_preparation'}:
                    raise PreparationError('Registry is not an isolated preparation database')
                db.execute('''CREATE TABLE IF NOT EXISTS cj_lab_preparation (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    evidence_json TEXT NOT NULL, evidence_sha256 TEXT NOT NULL)''')
                existing = _load(db)
                if existing:
                    if existing.review != review or existing.review_sha256 != approved_sha256:
                        raise PreparationError('Existing preparation differs; do not overwrite or retry')
                    db.execute('COMMIT')
                    return existing, False
                now = datetime.now(timezone.utc)
                _validate_retrieval(captured_at_utc, now)
                rec = LocalPreparation(str(uuid4()), review, approved_sha256,
                                       now.isoformat(), captured_at_utc.astimezone(timezone.utc).isoformat(), consent)
                db.execute('INSERT INTO cj_lab_preparation VALUES(1,?,?)',
                           (_canonical(asdict(rec)), rec.evidence_sha256))
                db.execute('COMMIT')
                return rec, True
            except BaseException:
                if db.in_transaction:
                    db.execute('ROLLBACK')
                raise
    except sqlite3.Error:
        raise PreparationError('Local preparation transaction failed') from None
