"""One pinned development-store inventory experiment, with no automatic retry.

Local consent is not user authentication or commercial inventory authority.
The durable claim is intentionally never reset, even after an uncertain outcome.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3

from supplier.batch.live_request_contract import INVENTORY_SET_QUANTITIES
from supplier.batch.live_response_policy import classify_shopify_response
from supplier.batch.live_store_identity import ShopifyStoreIdentityReadOnly
from supplier.execution.readback import INVENTORY_READBACK_QUERY
from supplier.mapping.cj_shopify_review import SHOPIFY_VARIANT_REVIEW_QUERY
from supplier.lifecycle.cj_lab_location_review import (
    SHOP, DOMAIN, PRODUCT, VARIANT, ITEM, LOCATION, SKU,
)
from supplier.lifecycle.cj_lab_preparation import (
    inspect_preparation, validate_review, _validate_retrieval,
)
from supplier.lifecycle.cj_lab_simulated_execution import inspect_simulation, TARGET

API_VERSION = '2026-07'
SWITCH = 'CJ_LAB_LIVE_WRITES'
CLAIMED = 'DISPATCH_CLAIMED_OUTCOME_UNKNOWN'
RECEIPTS = {CLAIMED, 'ACKNOWLEDGED_NEEDS_READBACK', 'USER_ERRORS_REQUIRE_REVIEW',
            'UNKNOWN_REQUIRES_REVIEW', 'NOT_SENT_AFTER_CLAIM'}


class LiveLabError(ValueError):
    """Sanitized fail-closed error."""


def guard(*, execute=False):
    if 'SUPPLIER_SYNC_LIVE_WRITES' in os.environ:
        raise LiveLabError('Remove the older live-write switch')
    if execute:
        if os.environ.get(SWITCH) != 'true':
            raise LiveLabError('Dedicated laboratory live-write switch is off')
    elif SWITCH in os.environ:
        raise LiveLabError('Remove the laboratory live-write switch for read-only modes')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=True).encode()).hexdigest()


def load_prepared(prep_db, sim_db):
    rec = inspect_preparation(prep_db)
    if rec is None:
        raise LiveLabError('No saved preparation')
    s = inspect_simulation(prep_db, sim_db)
    if (s is None or s.state != TARGET or s.fake_available != 5
            or s.fake_effects_committed != 1 or s.dispatch_claims != 1
            or s.preparation_id != rec.preparation_id or s.evidence_sha256 != rec.evidence_sha256):
        raise LiveLabError('Verified successful offline rehearsal required')
    validate_review(rec.review)
    if (rec.review.baseline_available, rec.review.hypothetical_quantity, rec.review.lab_cap) != (0,5,5):
        raise LiveLabError('Only the pinned zero-to-five lab scenario is supported')
    return rec


def request_for(rec):
    validate_review(rec.review)
    if (rec.review.baseline_available, rec.review.hypothetical_quantity, rec.review.lab_cap) != (0,5,5):
        raise LiveLabError('Invalid pinned laboratory quantity')
    return {'query': INVENTORY_SET_QUANTITIES, 'variables': {
        'input': {'name': 'available', 'reason': 'correction',
                  'referenceDocumentUri': f'shopify-automation-lab://v2/operations/{rec.preparation_id}',
                  'quantities': [{'inventoryItemId': ITEM, 'locationId': LOCATION,
                                  'quantity': 5, 'changeFromQuantity': 0}]},
        'idempotencyKey': rec.preparation_id}}


def request_sha(rec):
    return digest({'shop': SHOP, 'domain': DOMAIN, 'api_version': API_VERSION,
                   'evidence_sha256': rec.evidence_sha256, 'request': request_for(rec)})


def consent(rec):
    return f'EXECUTE LAB ONLY {SKU} 0 TO 5 {rec.preparation_id} {request_sha(rec)}'


def check_client(client):
    if getattr(client, 'store_domain', None) != DOMAIN or getattr(client, 'api_version', None) != API_VERSION:
        raise LiveLabError('Pinned Shopify domain and API version 2026-07 required')


def verify_fresh(rec, review, captured, client):
    check_client(client)
    validate_review(review)
    if review != rec.review or review.review_sha256 != rec.review_sha256:
        raise LiveLabError('Fresh review differs from saved preparation; stop for investigation')
    _validate_retrieval(captured, datetime.now(timezone.utc))


def safe_path(path, *other_paths):
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink() or any(path.resolve() == Path(p).resolve() for p in other_paths):
        raise LiveLabError('Live journal must be isolated')
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise LiveLabError('Invalid live journal path')
    return path


def _read(db, rec):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if tables != {'cj_lab_live_claim'}:
        raise LiveLabError('Invalid journal schema; do not recreate or retry')
    rows = db.execute('SELECT preparation_id,evidence_sha256,request_sha256,claimed_at,receipt FROM cj_lab_live_claim').fetchall()
    if len(rows) != 1:
        raise LiveLabError('Invalid journal claim count; do not recreate or retry')
    p,e,h,t,s = rows[0]
    try:
        valid_time = datetime.fromisoformat(t).utcoffset() == timezone.utc.utcoffset(None)
    except (ValueError, TypeError):
        valid_time = False
    if (p,e,h) != (rec.preparation_id,rec.evidence_sha256,request_sha(rec)) or not valid_time or s not in RECEIPTS:
        raise LiveLabError('Journal binding invalid; do not retry')
    return s


def inspect_claim(path, rec):
    path = safe_path(path)
    if not path.exists():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
            db.execute('PRAGMA query_only=ON')
            return _read(db,rec)
    except sqlite3.Error:
        raise LiveLabError('Live journal unreadable; do not retry') from None


def claim_once(path, rec):
    """Exclusive creation prevents competing CLI processes from dispatching twice.

    A crash even before table creation leaves a blocking file, not a retry signal.
    """
    path = safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise LiveLabError('Existing live journal: no redispatch; inspect/recover only') from None
    os.close(fd)
    with closing(sqlite3.connect(path, isolation_level=None, timeout=5)) as db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE cj_lab_live_claim (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), preparation_id TEXT NOT NULL,
            evidence_sha256 TEXT NOT NULL, request_sha256 TEXT NOT NULL,
            claimed_at TEXT NOT NULL, receipt TEXT NOT NULL)''')
        db.execute('INSERT INTO cj_lab_live_claim VALUES(1,?,?,?,?,?)',
                   (rec.preparation_id,rec.evidence_sha256,request_sha(rec),
                    datetime.now(timezone.utc).isoformat(),CLAIMED))
        db.execute('COMMIT')
        if _read(db, rec) != CLAIMED:
            raise LiveLabError('Claim verification failed; do not retry')


def record_receipt(path, rec, state):
    if state not in RECEIPTS - {CLAIMED}:
        raise LiveLabError('Invalid receipt')
    with closing(sqlite3.connect(safe_path(path).resolve().as_uri()+'?mode=rw',uri=True,
                                isolation_level=None,timeout=5)) as db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        if _read(db,rec) != CLAIMED:
            raise LiveLabError('Existing receipt must not be overwritten')
        if db.execute('UPDATE cj_lab_live_claim SET receipt=? WHERE singleton=1 AND receipt=?',
                      (state,CLAIMED)).rowcount != 1:
            raise LiveLabError('Receipt update conflict')
        db.execute('COMMIT')


def send_http_once(client, rec):
    """One pinned HTTPS POST, with redirects and transport retries disabled."""
    import requests
    from requests.adapters import HTTPAdapter
    check_client(client)
    token = getattr(client, 'access_token', None)
    if type(token) is not str or not token.strip():
        raise LiveLabError('Fresh authenticated client token required')
    with requests.Session() as session:
        session.trust_env = False
        session.mount('https://', HTTPAdapter(max_retries=0))
        response = session.post(f'https://{DOMAIN}/admin/api/{API_VERSION}/graphql.json',
            json=request_for(rec), headers={'Content-Type':'application/json',
                 'X-Shopify-Access-Token':token}, timeout=(10,15), allow_redirects=False, verify=True)
        if response.status_code != 200 or response.headers.get('X-Shopify-API-Version') != API_VERSION:
            raise LiveLabError('Mutation HTTP outcome or API version uncertain')
        return response.json()


def read_quantity(client):
    """Independent strict readback, also checks the draft identity after the write."""
    check_client(client)
    identity = ShopifyStoreIdentityReadOnly(client)
    before = identity.read()
    if before.shop_id != SHOP or before.domain != DOMAIN:
        raise LiveLabError('Readback store mismatch')
    data = client.graphql(SHOPIFY_VARIANT_REVIEW_QUERY, {'id': VARIANT})
    node = data.get('productVariant') if type(data) is dict else None
    if type(node) is not dict:
        raise LiveLabError('Readback variant unavailable')
    product, item = node.get('product'), node.get('inventoryItem')
    if (node.get('id') != VARIANT or node.get('sku') != SKU or type(product) is not dict
            or product.get('id') != PRODUCT or product.get('status') != 'DRAFT'
            or type(item) is not dict or item.get('id') != ITEM or item.get('tracked') is not True):
        raise LiveLabError('Readback draft identity mismatch')
    data = client.graphql(INVENTORY_READBACK_QUERY, {'inventoryItemId':ITEM,'locationId':LOCATION})
    item = data.get('inventoryItem') if type(data) is dict else None
    if type(item) is not dict or item.get('id') != ITEM or item.get('sku') != SKU or item.get('tracked') is not True:
        raise LiveLabError('Readback inventory identity mismatch')
    level = item.get('inventoryLevel'); loc = level.get('location') if type(level) is dict else None
    if type(level) is not dict or level.get('isActive') is not True or type(loc) is not dict or loc.get('id') != LOCATION or loc.get('isActive') is not True:
        raise LiveLabError('Readback level not active')
    q = level.get('quantities')
    if type(q) is not list or len(q) != 1 or type(q[0]) is not dict or q[0].get('name') != 'available' or type(q[0].get('quantity')) is not int:
        raise LiveLabError('Readback available quantity ambiguous')
    if identity.read() != before:
        raise LiveLabError('Readback store changed')
    return q[0]['quantity']


def classify_receipt(raw, rec):
    result = classify_shopify_response(raw, expected_reference_uri=request_for(rec)['variables']['input']['referenceDocumentUri']).status.value
    if result != 'ACKNOWLEDGED_NEEDS_READBACK':
        return result
    data = raw.get('data', raw)
    changes = data['inventorySetQuantities']['inventoryAdjustmentGroup']['changes']
    available = [c for c in changes if c['name'] == 'available']
    if (len(available) != 1 or available[0]['delta'] != 5
            or available[0].get('quantityAfterChange') not in (None, 5)):
        return 'UNKNOWN_REQUIRES_REVIEW'
    return result


def classify_quantity(q):
    return 'TARGET_OBSERVED' if q == 5 else 'BASELINE_OBSERVED_NO_RETRY' if q == 0 else 'DIVERGENCE_NO_RETRY'


def execute_once(*, rec, path, client, review, captured, approved_sha, confirmation):
    guard(execute=True)
    if (type(approved_sha) is not str or not hmac.compare_digest(approved_sha,request_sha(rec))
            or type(confirmation) is not str or not hmac.compare_digest(confirmation,consent(rec))):
        raise LiveLabError('Exact request hash and separate live consent required')
    if inspect_claim(path,rec) is not None:
        raise LiveLabError('Existing live claim: no redispatch; inspect/recover only')
    verify_fresh(rec,review,captured,client)
    claim_once(path,rec)
    # All failures after the durable claim prohibit future dispatch, even if no send occurred.
    try:
        guard(execute=True)
        _validate_retrieval(captured,datetime.now(timezone.utc))
    except Exception:
        record_receipt(path,rec,'NOT_SENT_AFTER_CLAIM')
        return 'NOT_SENT_AFTER_CLAIM',0
    try:
        raw = send_http_once(client,rec)
        result = classify_receipt(raw,rec)
    except Exception:
        result = 'UNKNOWN_REQUIRES_REVIEW'
    record_receipt(path,rec,result)
    return result,1
