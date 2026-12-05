"""Immutable, sanitized evidence for ONE real batch mutation attempt.

Never persist tokens, raw HTTP responses, GraphQL message strings or credentials.
A receipt says what the API *reported*, not whether inventory was changed.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Callable, ContextManager

from supplier.batch.live_recovery_models import RecoveryConflict, RecoveryEventKind
from supplier.batch.live_recovery_repository import (
    SupplierLiveBatchRecoveryRepository, _canonical, _hash,
)
from supplier.batch.live_response_policy import ResponseAssessment, SimulatedResponseStatus

_REASON = re.compile(r"[A-Z][A-Z0-9_]{0,71}\Z")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS supplier_live_batch_real_receipts (
    operation_id TEXT PRIMARY KEY,
    request_digest TEXT NOT NULL,
    response_status TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    receipt_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(operation_id) REFERENCES supplier_live_batch_intents(operation_id)
);
CREATE TRIGGER IF NOT EXISTS trg_supplier_real_receipts_no_update
BEFORE UPDATE ON supplier_live_batch_real_receipts BEGIN
 SELECT RAISE(ABORT, 'real receipts are immutable');
END;
CREATE TRIGGER IF NOT EXISTS trg_supplier_real_receipts_no_delete
BEFORE DELETE ON supplier_live_batch_real_receipts BEGIN
 SELECT RAISE(ABORT, 'real receipts are append only');
END;
"""


@dataclass(frozen=True, slots=True)
class RealResponseReceipt:
    operation_id: str
    request_digest: str
    status: SimulatedResponseStatus
    reason_code: str
    receipt_sha256: str


def _fingerprint(op: str, digest: str, status: str, reason: str) -> str:
    return _hash(_canonical({
        "operation_id": op,
        "request_digest": digest,
        "response_status": status,
        "reason_code": reason,
    }))


class SupplierLiveBatchRealReceiptRepository:
    def __init__(self, *, connection_factory: Callable[[], ContextManager[sqlite3.Connection]]) -> None:
        self._connection_factory = connection_factory

    def record(self, *, recovery_repository: SupplierLiveBatchRecoveryRepository,
               operation_id: str, assessment: ResponseAssessment) -> RealResponseReceipt:
        if self._connection_factory is not recovery_repository._connection_factory:
            raise RecoveryConflict("response ledger and recovery journal must share one database")
        if (not isinstance(assessment, ResponseAssessment)
                or not isinstance(assessment.status, SimulatedResponseStatus)
                or assessment.automatic_retry_allowed or assessment.inventory_verified
                or type(assessment.reason_code) is not str
                or _REASON.fullmatch(assessment.reason_code) is None):
            raise RecoveryConflict("unsafe real response assessment")
        snapshot = recovery_repository.load_snapshot(operation_id)
        events = recovery_repository.events(operation_id)
        if not events or events[0].kind is not RecoveryEventKind.DISPATCH_ARMED:
            raise RecoveryConflict("real receipt requires an earlier durable dispatch arm")
        fields = (
            operation_id, snapshot.request_digest, assessment.status.value,
            assessment.reason_code,
            _fingerprint(operation_id, snapshot.request_digest,
                         assessment.status.value, assessment.reason_code),
        )
        with self._connection_factory() as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("""SELECT operation_id,request_digest,response_status,
                reason_code,receipt_sha256 FROM supplier_live_batch_real_receipts
                WHERE operation_id=?""", (operation_id,)).fetchone()
            if existing is None:
                db.execute("""INSERT INTO supplier_live_batch_real_receipts
                    (operation_id,request_digest,response_status,reason_code,receipt_sha256)
                    VALUES (?,?,?,?,?)""", fields)
            elif tuple(existing) != fields:
                raise RecoveryConflict("conflicting real response receipt")
        return RealResponseReceipt(operation_id, snapshot.request_digest,
                                   assessment.status, assessment.reason_code, fields[-1])
