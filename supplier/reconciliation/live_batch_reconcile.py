"""V2.8C: reconcile one already-dispatched live batch with a successful V1 sync.

Evidence only: immutable V2 request + hash-checked journal + actual response
receipt + successful *later* V1 run/change history + fresh Shopify readback.
Shopify API access is query-only; V1 SQLite is always opened read-only.
The optional MATCH record is written exclusively to the V2 operation DB.

A MATCH proves correlated observed state, NOT causation or supplier-feed truth.
No mutation/retry and no automatic resolution of uncertain outcomes.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from supplier.batch.live_readonly_archive import ReadOnlyRecoveryArchive
from supplier.batch.live_readonly_inspection import InspectionStatus, inspect_saved_operation, _targets
from supplier.batch.live_real_receipt_repository import _fingerprint as receipt_fingerprint
from supplier.batch.live_recovery_models import RecoveryEventKind
from supplier.batch.live_recovery_repository import _canonical, _hash
from supplier.batch.live_store_identity import ShopifyStoreIdentityReadOnly


class BatchReconciliationBlocked(ValueError):
    """Insufficient, stale or inconsistent proof. Never attempt a mutation."""


@dataclass(frozen=True, slots=True)
class BatchReconciliationEvidence:
    operation_id: str
    sync_run_id: int
    status: str
    request_digest: str
    evidence_sha256: str
    items: tuple[tuple[str, int, int, int], ...]  # sku, baseline, target, observed
    evidence_json: str


RECONCILIATION_SQL = """
CREATE TABLE IF NOT EXISTS supplier_live_batch_reconciliations (
    operation_id TEXT PRIMARY KEY,
    sync_run_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status = 'MATCH'),
    request_digest TEXT NOT NULL,
    evidence_sha256 TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(operation_id) REFERENCES supplier_live_batch_intents(operation_id)
);
CREATE TRIGGER IF NOT EXISTS trg_live_batch_reconcile_immutable_update
BEFORE UPDATE ON supplier_live_batch_reconciliations BEGIN
    SELECT RAISE(ABORT, 'live batch reconciliation is immutable');
END;
CREATE TRIGGER IF NOT EXISTS trg_live_batch_reconcile_immutable_delete
BEFORE DELETE ON supplier_live_batch_reconciliations BEGIN
    SELECT RAISE(ABORT, 'live batch reconciliation is append-only');
END;
"""


def _parse_utc(value: Any, label: str) -> datetime:
    if type(value) is not str:
        raise BatchReconciliationBlocked(f"invalid {label} timestamp")
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError as exc:
        raise BatchReconciliationBlocked(f"invalid {label} timestamp") from exc


def _v1_evidence(v1_db: Path, *, sync_run_id: int,
                 targets: tuple[tuple[str, dict], ...],
                 armed_at: str) -> tuple[dict, list[dict]]:
    if type(sync_run_id) is not int or sync_run_id <= 0:
        raise BatchReconciliationBlocked("positive V1 sync run id required")
    if not v1_db.is_file():
        raise BatchReconciliationBlocked("V1 SQLite database not found")
    armed_utc = _parse_utc(armed_at, "dispatch")
    try:
        with closing(sqlite3.connect(v1_db.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            run = db.execute("""SELECT id, status, started_at, completed_at,
                         variants_seen FROM sync_runs WHERE id=?""", (sync_run_id,)).fetchone()
            if run is None or run["status"] != "success" or run["completed_at"] is None:
                raise BatchReconciliationBlocked("requested V1 sync is not completed successfully")
            started = _parse_utc(run["started_at"], "V1 sync start")
            finished = _parse_utc(run["completed_at"], "V1 sync completion")
            if started < armed_utc or finished < started:
                raise BatchReconciliationBlocked("V1 sync was not started after the dispatch")
            if type(run["variants_seen"]) is not int or run["variants_seen"] < len(targets):
                raise BatchReconciliationBlocked("V1 sync variant count incomplete")

            details = []
            variant_ids: set[str] = set()
            for sku, target in targets:
                inventory_item = target["inventoryItemId"]
                rows = db.execute("""SELECT shopify_variant_id, sku, inventory_quantity,
                                    synced_at FROM variants WHERE inventory_item_id=?""", (inventory_item,)).fetchall()
                if len(rows) != 1:
                    raise BatchReconciliationBlocked("missing or ambiguous V1 inventory mapping")
                row = rows[0]
                if (row["sku"] != sku or type(row["inventory_quantity"]) is not int
                        or row["inventory_quantity"] != target["quantity"]
                        or not isinstance(row["shopify_variant_id"], str)
                        or not row["shopify_variant_id"].startswith("gid://shopify/ProductVariant/")
                        or row["shopify_variant_id"] in variant_ids):
                    raise BatchReconciliationBlocked("V1 SKU, variant or target inventory mismatch")
                variant_ids.add(row["shopify_variant_id"])
                if _parse_utc(row["synced_at"], "variant synced") < started:
                    raise BatchReconciliationBlocked("V1 variant was not synchronized during or after selected run")
                # Evidence that this V1 run actually detected the requested transition,
                # rather than only inheriting a target quantity from an earlier run.
                changes = db.execute("""SELECT id FROM variant_changes
                    WHERE shopify_variant_id=? AND field_name='inventory_quantity'
                      AND old_value=? AND new_value=?
                      AND detected_at>=? AND detected_at<=? ORDER BY id""", (
                    row["shopify_variant_id"], str(target["changeFromQuantity"]),
                    str(target["quantity"]), run["started_at"], run["completed_at"]
                )).fetchall()
                if len(changes) != 1:
                    raise BatchReconciliationBlocked("V1 sync lacks unique inventory transition evidence")
                details.append({
                    "sku": sku, "inventory_item_id": inventory_item,
                    "variant_id": row["shopify_variant_id"], "baseline": target["changeFromQuantity"],
                    "target": target["quantity"], "v1_observed": row["inventory_quantity"],
                    "variant_change_id": changes[0]["id"],
                })
            db.execute("ROLLBACK")
            return ({"id": sync_run_id, "started_at": run["started_at"],
                     "completed_at": run["completed_at"]}, details)
    except sqlite3.Error as exc:
        raise BatchReconciliationBlocked("V1 read-only evidence unavailable") from exc


def evaluate_batch_reconciliation(*, operation_db: Path | str, v1_db: Path | str,
                                  operation_id: str, sync_run_id: int,
                                  client: Any, expected_shop_id: str,
                                  expected_shop_domain: str) -> BatchReconciliationEvidence:
    """Check all three evidence sources, return a deterministic non-secret report.

    The client must be the configured, authenticated Shopify client. Its inventory
    reader should be restricted to the fixed allowlisted query by the caller.
    """
    op_path = Path(operation_db).resolve(strict=True)
    archive = ReadOnlyRecoveryArchive(op_path)
    snapshot, events = archive.load_verified(operation_id)
    if (len(events) < 2 or events[0].kind is not RecoveryEventKind.DISPATCH_ARMED
            or events[-1].kind is not RecoveryEventKind.READBACK_OBSERVED):
        raise BatchReconciliationBlocked("batch lacks durable dispatch and observed readback")
    targets = _targets(snapshot.payload)
    if any(e.kind == RecoveryEventKind.READBACK_FAILED for e in events):
        raise BatchReconciliationBlocked("batch has an unsuccessful readback requiring review")
    final_observations = events[-1].details.get("observations")
    if (not isinstance(final_observations, list) or len(final_observations) != 2):
        raise BatchReconciliationBlocked("incomplete durable readback evidence")
    for (sku, target), observation in zip(targets, final_observations):
        if (observation != {
            "sku": sku, "inventory_item_id": target["inventoryItemId"],
            "before": target["changeFromQuantity"], "after": target["quantity"],
            "observed": target["quantity"], "classification": "TARGET",
        }):
            raise BatchReconciliationBlocked("durable readback does not match both targets")

    # Verify the actual real-mutation receipt. Fake transport receipts are ignored.
    try:
        with closing(sqlite3.connect(op_path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            receipt = db.execute("""SELECT request_digest,response_status,reason_code,receipt_sha256
              FROM supplier_live_batch_real_receipts WHERE operation_id=?""", (operation_id,)).fetchone()
            arm_time = db.execute("""SELECT created_at FROM supplier_live_batch_dispatch_events
              WHERE operation_id=? AND sequence=1 AND kind='DISPATCH_ARMED'""", (operation_id,)).fetchone()
    except sqlite3.Error as exc:
        raise BatchReconciliationBlocked("real response receipt unavailable") from exc
    if (receipt is None or arm_time is None or receipt[0] != snapshot.request_digest
            or receipt[1] != "ACKNOWLEDGED_NEEDS_READBACK"
            or receipt[2] != "SHOPIFY_ACKNOWLEDGED_READBACK_REQUIRED"
            or receipt[3] != receipt_fingerprint(operation_id, *receipt[:3])):
        raise BatchReconciliationBlocked("real Shopify acknowledgment is missing or inconsistent")

    # V1 must have started a completed successful synchronization AFTER the arm.
    sync, variants = _v1_evidence(Path(v1_db), sync_run_id=sync_run_id,
                                  targets=targets, armed_at=arm_time[0])

    # Independent live Shopify readback AFTER the V1 observation. No mutation path.
    identity = ShopifyStoreIdentityReadOnly(client).read()
    if identity.shop_id != expected_shop_id or identity.domain != expected_shop_domain:
        raise BatchReconciliationBlocked("authenticated Shopify store differs from expected store")
    from supplier.batch.live_readonly_query_fence import ReadOnlyShopifyQueryFence
    from supplier.execution.readback import ShopifyInventoryReadbackAdapter
    fence = ReadOnlyShopifyQueryFence(client)
    inspection = inspect_saved_operation(archive=archive, operation_id=operation_id,
        readback_port=ShopifyInventoryReadbackAdapter(fence))
    if (inspection.status is not InspectionStatus.RECOVERY_TARGET_OBSERVED
            or inspection.successful_reads != len(targets)
            or len(inspection.items) != len(targets)
            or inspection.dispatch_event_count != len(events)):
        raise BatchReconciliationBlocked("fresh Shopify inventory is not at both targets")
    second_identity = ShopifyStoreIdentityReadOnly(client).read()
    if second_identity != identity:
        raise BatchReconciliationBlocked("Shopify store identity changed during reconciliation")
    # Prevent stamping a success after a new recovery event appeared mid-readback.
    _, final_events = archive.load_verified(operation_id)
    if final_events != events:
        raise BatchReconciliationBlocked("dispatch journal changed during reconciliation")
    pairs = tuple((i.sku, i.baseline, i.proposed, i.observed) for i in inspection.items)
    body = {
        "operation_id": operation_id, "sync_run": sync,
        "shop_id": identity.shop_id, "shop_domain": identity.domain,
        "location_id": snapshot.payload["location_id"],
        "request_digest": snapshot.request_digest,
        "snapshot_sha256": snapshot.payload_sha256,
        "dispatch_tip_hash": events[-1].event_hash,
        "dispatch_event_count": len(events),
        "real_receipt_sha256": receipt[3],
        "v1_variants": variants,
        "fresh_shopify": [{"sku": i.sku, "observed": i.observed} for i in inspection.items],
        "status": "MATCH",
        "interpretation": "correlated observed state, not causation or verified supplier source",
    }
    encoded = _canonical(body)
    return BatchReconciliationEvidence(operation_id, sync_run_id, "MATCH",
        snapshot.request_digest, _hash(encoded), pairs, encoded)


def record_batch_reconciliation(*, operation_db: Path | str,
                                evidence: BatchReconciliationEvidence) -> bool:
    """Persist one immutable MATCH in the existing V2 operation database.

    True = newly recorded; False = same record already existed. Any conflicting
    operation ID or changed journal evidence is rejected. Never writes V1.
    """
    if not isinstance(evidence, BatchReconciliationEvidence) or evidence.status != "MATCH":
        raise BatchReconciliationBlocked("only verified MATCH evidence may be recorded")
    if _hash(evidence.evidence_json) != evidence.evidence_sha256:
        raise BatchReconciliationBlocked("reconciliation evidence checksum invalid")
    body = json.loads(evidence.evidence_json)
    if (body.get("operation_id") != evidence.operation_id
            or body.get("sync_run", {}).get("id") != evidence.sync_run_id
            or body.get("request_digest") != evidence.request_digest
            or body.get("status") != "MATCH"):
        raise BatchReconciliationBlocked("reconciliation evidence identity invalid")
    path = Path(operation_db).resolve(strict=True)
    try:
        with closing(sqlite3.connect(path, timeout=10)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(RECONCILIATION_SQL)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT request_digest FROM supplier_live_batch_intents
                       WHERE operation_id=?""", (evidence.operation_id,)).fetchone()
            if row is None or row[0] != evidence.request_digest:
                raise BatchReconciliationBlocked("operation intent changed or is missing")
            tip = db.execute("""SELECT COUNT(*) FROM supplier_live_batch_dispatch_events
                    WHERE operation_id=?""", (evidence.operation_id,)).fetchone()
            if tip is None or tip[0] != body["dispatch_event_count"]:
                raise BatchReconciliationBlocked("dispatch journal changed before reconciliation write")
            last = db.execute("""SELECT event_hash FROM supplier_live_batch_dispatch_events
                WHERE operation_id=? ORDER BY sequence DESC LIMIT 1""", (evidence.operation_id,)).fetchone()
            if last is None or last[0] != body["dispatch_tip_hash"]:
                raise BatchReconciliationBlocked("dispatch journal tip changed")
            receipt = db.execute("""SELECT receipt_sha256 FROM supplier_live_batch_real_receipts
                       WHERE operation_id=?""", (evidence.operation_id,)).fetchone()
            if receipt is None or receipt[0] != body["real_receipt_sha256"]:
                raise BatchReconciliationBlocked("real receipt changed")
            old = db.execute("""SELECT sync_run_id,status,request_digest,evidence_sha256,evidence_json
              FROM supplier_live_batch_reconciliations WHERE operation_id=?""", (evidence.operation_id,)).fetchone()
            expected = (evidence.sync_run_id, "MATCH", evidence.request_digest,
                        evidence.evidence_sha256, evidence.evidence_json)
            if old is not None:
                if tuple(old) != expected:
                    raise BatchReconciliationBlocked("different reconciliation already recorded for operation")
                db.commit()
                return False
            db.execute("""INSERT INTO supplier_live_batch_reconciliations
              (operation_id,sync_run_id,status,request_digest,evidence_sha256,evidence_json)
              VALUES (?,?,?,?,?,?)""", (evidence.operation_id, *expected))
            db.commit()
            return True
    except sqlite3.Error as exc:
        raise BatchReconciliationBlocked("reconciliation database could not be updated") from exc
