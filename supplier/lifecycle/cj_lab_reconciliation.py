"""Correlate an acknowledged lab mutation with Shopify reads and V1 history.

No dispatch, no CJ calls, no writes to existing databases. A match records
observations, not causation, source freshness or commercial inventory authority.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3

from supplier.lifecycle import cj_lab_live_execution as live
from supplier.batch.live_store_identity import SHOP_IDENTITY_QUERY
from supplier.mapping.cj_shopify_review import SHOPIFY_VARIANT_REVIEW_QUERY
from supplier.execution.readback import INVENTORY_READBACK_QUERY

ACK = 'ACKNOWLEDGED_NEEDS_READBACK'


class ReconciliationError(ValueError):
    """Sanitized reconciliation failure; never retry a mutation."""


def _utc(value, *, legacy=False):
    try:
        if type(value) is not str:
            raise ValueError
        if legacy:
            return datetime.strptime(value, '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
        dt = datetime.fromisoformat(value)
        if dt.utcoffset() != timezone.utc.utcoffset(None):
            raise ValueError
        return dt
    except (TypeError, ValueError, OverflowError):
        raise ReconciliationError('Invalid evidence timestamp') from None


def _ro(path):
    path = live.safe_path(path)
    if not path.is_file():
        raise ReconciliationError('Required evidence database missing')
    db = sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=5)
    db.execute('PRAGMA query_only=ON')
    return db


def claim_evidence(path, rec):
    live.guard()
    with closing(_ro(path)) as db:
        db.execute('BEGIN')
        if live._read(db,rec) != ACK:
            raise ReconciliationError('Acknowledged live claim required; investigate, never redispatch')
        claimed, = db.execute('SELECT claimed_at FROM cj_lab_live_claim').fetchone()
    if _utc(claimed) < _utc(rec.recorded_at_utc):
        raise ReconciliationError('Claim predates preparation')
    return {'preparation_id':rec.preparation_id, 'preparation_evidence_sha256':rec.evidence_sha256,
            'request_sha256':live.request_sha(rec), 'claimed_at_utc':claimed, 'receipt':ACK,
            'shop':live.SHOP, 'variant':live.VARIANT, 'item':live.ITEM, 'location':live.LOCATION,
            'sku':live.SKU, 'baseline':0, 'target':5}


def v1_evidence(path, rec, claim, run_id):
    """Require the latest successful snapshot and exactly one matching transition."""
    if type(run_id) is not int or run_id <= rec.review.v1_sync_run:
        raise ReconciliationError('A later V1 sync run is required')
    with closing(_ro(path)) as db:
        db.execute('BEGIN')
        latest = db.execute('SELECT id,status,started_at,completed_at,variants_seen FROM sync_runs ORDER BY id DESC LIMIT 1').fetchone()
        if not latest or latest[0] != run_id or latest[1] != 'success' or type(latest[4]) is not int or latest[4] < 1:
            raise ReconciliationError('Selected run must be the latest successful V1 run')
        start,end = (_utc(t,legacy=True) for t in latest[2:4])
        if not _utc(claim['claimed_at_utc']) < start <= end <= datetime.now(timezone.utc):
            raise ReconciliationError('V1 run chronology does not follow live claim')
        rows = db.execute('SELECT shopify_variant_id,shopify_product_id,sku,inventory_item_id,inventory_quantity,synced_at FROM variants WHERE shopify_variant_id=? OR inventory_item_id=?', (live.VARIANT,live.ITEM)).fetchall()
        if len(rows) != 1 or rows[0][:5] != (live.VARIANT,live.PRODUCT,live.SKU,live.ITEM,5) or type(rows[0][4]) is not int:
            raise ReconciliationError('V1 exact identity or inventory mismatch')
        synced = _utc(rows[0][5],legacy=True)
        if not start <= synced <= end:
            raise ReconciliationError('V1 variant is outside selected sync window')
        changes = db.execute('''SELECT id,old_value,new_value,detected_at FROM variant_changes
          WHERE shopify_variant_id=? AND field_name='inventory_quantity'
            AND detected_at>=? AND detected_at<=? ORDER BY id''', (live.VARIANT,latest[2],latest[3])).fetchall()
        if len(changes) != 1 or changes[0][1:3] != ('0','5') or type(changes[0][0]) is not int or changes[0][0] < 1:
            raise ReconciliationError('V1 lacks a unique zero-to-five history transition')
        return {'run_id':run_id, 'started_at_utc':latest[2], 'completed_at_utc':latest[3],
                'variant_synced_at_utc':rows[0][5], 'change_id':changes[0][0],
                'change_detected_at_utc':changes[0][3], 'quantity':5}


class PinnedReadFence:
    """Expose only the three exact readback queries; never proxy a mutation."""
    def __init__(self, client):
        live.check_client(client)
        self._client = client
        self.store_domain = live.DOMAIN
        self.api_version = live.API_VERSION

    def graphql(self, query, variables):
        allowed = {SHOP_IDENTITY_QUERY:{}, SHOPIFY_VARIANT_REVIEW_QUERY:{'id':live.VARIANT},
                   INVENTORY_READBACK_QUERY:{'inventoryItemId':live.ITEM,'locationId':live.LOCATION}}
        if query not in allowed or variables != allowed[query]:
            raise ReconciliationError('Query outside reconciliation read allowlist')
        result = self._client.graphql(query,variables)
        if query == SHOPIFY_VARIANT_REVIEW_QUERY:
            quantity = result['productVariant']['inventoryQuantity']
            if type(quantity) is not int or quantity != 5:
                raise ReconciliationError('Live aggregate inventory differs from V1 target')
        return result


def evaluate(*, prep, sim, journal, v1, output, run_id, client_factory):
    live.guard()
    live.safe_path(output,prep,sim,journal,v1)
    live.safe_path(journal,prep,sim,v1)
    rec = live.load_prepared(prep,sim)
    claim = claim_evidence(journal,rec)
    snapshot = v1_evidence(v1,rec,claim,run_id)
    fence = PinnedReadFence(client_factory())
    live.guard()  # .env may have been loaded by client construction
    quantity = live.read_quantity(fence)
    if type(quantity) is not int or quantity != 5:
        raise ReconciliationError('Independent location readback differs from target')
    observed = datetime.now(timezone.utc).isoformat()
    if claim_evidence(journal,rec) != claim or v1_evidence(v1,rec,claim,run_id) != snapshot or live.load_prepared(prep,sim) != rec:
        raise ReconciliationError('Evidence changed during reconciliation')
    return {'kind':'CJ_LAB_RECONCILIATION_V1', 'status':'MATCH', 'claim':claim,
            'v1':snapshot, 'location_quantity':quantity, 'observed_at_utc':observed,
            'commercial_authority_verified':False, 'mutation_attribution_proven':False}


def _canonical(evidence):
    return json.dumps(evidence,sort_keys=True,separators=(',',':'),ensure_ascii=True)


def _validate(evidence, claim, rec):
    try:
        v = evidence['v1']
        start,end,synced,changed = (_utc(v[k],legacy=True) for k in ('started_at_utc','completed_at_utc','variant_synced_at_utc','change_detected_at_utc'))
        if (set(evidence) != {'kind','status','claim','v1','location_quantity','observed_at_utc','commercial_authority_verified','mutation_attribution_proven'}
            or evidence['kind'] != 'CJ_LAB_RECONCILIATION_V1' or evidence['status'] != 'MATCH'
            or evidence['claim'] != claim or type(evidence['location_quantity']) is not int or evidence['location_quantity'] != 5
            or evidence['commercial_authority_verified'] is not False or evidence['mutation_attribution_proven'] is not False
            or set(v) != {'run_id','started_at_utc','completed_at_utc','variant_synced_at_utc','change_id','change_detected_at_utc','quantity'}
            or type(v['quantity']) is not int or v['quantity'] != 5 or type(v['run_id']) is not int or v['run_id'] <= rec.review.v1_sync_run
            or type(v['change_id']) is not int or v['change_id'] < 1
            or not _utc(claim['claimed_at_utc']) < start <= synced <= end <= _utc(evidence['observed_at_utc'])
            or not start <= changed <= end):
            raise ValueError
    except (KeyError,TypeError,ValueError):
        raise ReconciliationError('Invalid durable reconciliation evidence') from None


def inspect(*, prep, sim, journal, v1, output):
    live.guard()
    path = live.safe_path(output,prep,sim,journal,v1)
    if not path.exists():
        return None
    rec = live.load_prepared(prep,sim)
    claim = claim_evidence(journal,rec)
    with closing(_ro(path)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables != {'cj_lab_reconciliation'}:
            raise ReconciliationError('Invalid reconciliation registry')
        rows = db.execute('SELECT evidence_json,evidence_sha256 FROM cj_lab_reconciliation').fetchall()
        if len(rows) != 1:
            raise ReconciliationError('Invalid reconciliation row count')
        payload,sha = rows[0]
        evidence = json.loads(payload)
        if _canonical(evidence) != payload or live.digest(evidence) != sha:
            raise ReconciliationError('Reconciliation fingerprint mismatch')
        _validate(evidence,claim,rec)
        return evidence


def record(*, prep, sim, journal, v1, output, run_id, client_factory):
    """Record only freshly evaluated evidence; preserve the first observation."""
    paths = dict(prep=prep,sim=sim,journal=journal,v1=v1,output=output)
    existing = inspect(**paths)
    evidence = evaluate(**paths,run_id=run_id,client_factory=client_factory)
    if existing is not None:
        if {k:v for k,v in existing.items() if k!='observed_at_utc'} != {k:v for k,v in evidence.items() if k!='observed_at_utc'}:
            raise ReconciliationError('Existing reconciliation conflicts with fresh evidence')
        return existing,False
    path = live.safe_path(output,prep,sim,journal,v1)
    rec = live.load_prepared(prep,sim)
    _validate(evidence,claim_evidence(journal,rec),rec)
    live.guard()
    path.parent.mkdir(parents=True,exist_ok=True)
    try:
        fd = os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except FileExistsError:
        raise ReconciliationError('Concurrent record creation; inspect, do not recreate') from None
    os.close(fd)
    with closing(sqlite3.connect(path,isolation_level=None,timeout=5)) as db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE cj_lab_reconciliation (singleton INTEGER PRIMARY KEY CHECK(singleton=1), evidence_json TEXT NOT NULL, evidence_sha256 TEXT NOT NULL)')
        db.execute('INSERT INTO cj_lab_reconciliation VALUES(1,?,?)',(_canonical(evidence),live.digest(evidence)))
        for op in ('UPDATE','DELETE'):
            db.execute(f"CREATE TRIGGER immutable_{op.lower()} BEFORE {op} ON cj_lab_reconciliation BEGIN SELECT RAISE(ABORT,'immutable reconciliation'); END")
        db.execute('COMMIT')
    if inspect(**paths) != evidence:
        raise ReconciliationError('Durable reconciliation verification failed')
    return evidence,True
