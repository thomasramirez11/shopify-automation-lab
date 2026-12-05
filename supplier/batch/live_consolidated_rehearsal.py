"""V2.8B/12: compose existing real READ-ONLY gates and durable FAKE batch dispatch.

This is a single integration path, not another standalone safety policy.

- One authenticated, shop-pinned live inspection yields the SAME validated request.
- Intent + immutable request snapshot are committed atomically in temporary SQLite.
- Existing pinned risk policy and fresh saved-operation review are reused.
- The existing durable fake sender arms once and records a sanitized receipt.

NO live mutation sender is imported or exposed. No project database is modified.
A synthetic proposal does not establish supplier inventory authority.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from supplier.batch.live_fake_receipt_repository import SupplierLiveBatchFakeReceiptRepository
from supplier.batch.live_fake_sender import ScriptedFakeShopifyTransport, SupplierLiveBatchFakeSender
from supplier.batch.live_intent_repository import SupplierLiveBatchIntentRepository
from supplier.batch.live_pinned_readonly_controller import (
    PinnedReadOnlyStatus, inspect_pinned_live_candidate,
)
from supplier.batch.live_readonly_archive import ReadOnlyRecoveryArchive
from supplier.batch.live_readonly_query_fence import ReadOnlyShopifyQueryFence
from supplier.batch.live_recovery_repository import SupplierLiveBatchRecoveryRepository
from supplier.batch.live_recovery_service import SupplierLiveBatchRecoveryService
from supplier.batch.live_risk_budget import (
    ControlledTestBudget, RiskStatus, assess_test_operation,
)
from supplier.batch.live_sender_rehearsal import (
    RehearsalStatus, SupplierBatchSenderRehearsal,
)
from supplier.execution.readback import ShopifyInventoryReadbackAdapter


class ConsolidatedStatus(str, Enum):
    INPUT_BLOCKED = "INPUT_BLOCKED"
    PINNED_INSPECTION_BLOCKED = "PINNED_INSPECTION_BLOCKED"
    INTEGRATION_BLOCKED = "INTEGRATION_BLOCKED"
    RISK_BLOCKED = "RISK_BLOCKED"
    REVIEW_BLOCKED = "REVIEW_BLOCKED"
    FAKE_ACK_NEEDS_READBACK = "FAKE_ACK_NEEDS_READBACK"
    FAKE_USER_ERRORS = "FAKE_USER_ERRORS"
    FAKE_UNKNOWN = "FAKE_UNKNOWN"


@dataclass(frozen=True, slots=True)
class ConsolidatedResult:
    status: ConsolidatedStatus
    operation_id: str | None = None
    shop_id: str | None = None
    pinned_status: str | None = None
    risk_status: str | None = None
    inventory_queries: int = 0
    shop_identity_queries: int = 0
    fake_send_calls: int = 0
    journal_events: int = 0
    recovery_state: str | None = None
    live_execution_allowed: bool = False
    automatic_retry_allowed: bool = False
    project_sqlite_writes: int = 0
    live_shopify_writes: int = 0


def rehearse_consolidated_batch(
    *, client: Any, expected_shop_id: str, location_id: str,
    plan: Any, manifest: Any, approval_report: Any, target_resolver: Any,
    budget: ControlledTestBudget, proposal_source: str,
    transport: ScriptedFakeShopifyTransport,
) -> ConsolidatedResult:
    """Run the entire *existing* two-item pipeline using a strict fake writer.

    The real Shopify client is used ONLY by identity and inventory allowlisted
    query adapters. A temporary DB is created inside this function to prevent
    accidental writes to the user's V1 SQLite or production recovery database.
    """
    if (type(transport) is not ScriptedFakeShopifyTransport
            or type(budget) is not ControlledTestBudget
            or location_id != budget.location_id
            or proposal_source != "CONTROLLED_TEST_SYNTHETIC"):
        return ConsolidatedResult(ConsolidatedStatus.INPUT_BLOCKED)

    # 1. Authenticated shop pin + 4 inventory reads, same validated request.
    pinned = inspect_pinned_live_candidate(
        client=client, expected_shop_id=expected_shop_id,
        expected_location_id=location_id, plan=plan, manifest=manifest,
        approval_report=approval_report, target_resolver=target_resolver,
    )
    base = dict(
        shop_id=pinned.shop_id,
        pinned_status=pinned.status.value,
        inventory_queries=pinned.inventory_reads,
        shop_identity_queries=pinned.shop_identity_reads,
    )
    if (pinned.status is not PinnedReadOnlyStatus.BASELINES_MATCH
            or pinned.prepared_batch is None
            or pinned.shop_domain != budget.store_domain
            or not pinned.can_continue_to_operator_review):
        return ConsolidatedResult(ConsolidatedStatus.PINNED_INSPECTION_BLOCKED, **base)

    prepared = pinned.prepared_batch
    operation_id = prepared.preview.operation_id
    base["operation_id"] = operation_id

    # 2. A wholly isolated temporary DB for the immutable intent, snapshot,
    #    dispatch journal, and fake receipt. No caller-controlled DB path.
    with TemporaryDirectory(prefix="shopify-v2-8b12-") as directory:
        path = Path(directory) / "batch_rehearsal.sqlite3"

        @contextmanager
        def connection():
            db = sqlite3.connect(path)
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

        service = SupplierLiveBatchRecoveryService(
            intent_repository=SupplierLiveBatchIntentRepository(connection_factory=connection),
            recovery_repository=SupplierLiveBatchRecoveryRepository(connection_factory=connection),
        )
        try:
            service.prepare(prepared)  # atomic intent + immutable request snapshot
            archive = ReadOnlyRecoveryArchive(path)
        except Exception:
            return ConsolidatedResult(ConsolidatedStatus.INTEGRATION_BLOCKED, **base)

        # 3. Independent fresh reads of the saved CAS baselines, constrained
        #    by an independently pinned per-SKU risk policy. The shop domain
        #    comes from the authenticated identity query, not from user input.
        fence = ReadOnlyShopifyQueryFence(client)
        readback = ShopifyInventoryReadbackAdapter(fence)
        try:
            risk = assess_test_operation(
                archive=archive, operation_id=operation_id,
                expected_plan_fingerprint=prepared.plan_fingerprint,
                expected_manifest_fingerprint=prepared.manifest_fingerprint,
                observed_store_domain=pinned.shop_domain,
                proposal_source=proposal_source, budget=budget,
                readback_port=readback,
            )
        except Exception:
            return ConsolidatedResult(ConsolidatedStatus.RISK_BLOCKED, **base)
        base["inventory_queries"] += fence.read_queries
        base["risk_status"] = risk.status.value
        if (risk.status is not RiskStatus.REVIEW_OK_FOR_FURTHER_DESIGN
                or risk.reviewed_fingerprint is None
                or risk.live_execution_allowed or risk.automatic_retry_allowed):
            return ConsolidatedResult(ConsolidatedStatus.RISK_BLOCKED, **base)

        # 4. The pre-existing composed sender repeats its fresh review and
        #    durably arms dispatch BEFORE calling the exact scripted FAKE.
        sender = SupplierLiveBatchFakeSender(
            recovery_service=service,
            receipt_repository=SupplierLiveBatchFakeReceiptRepository(connection_factory=connection),
        )
        runner = SupplierBatchSenderRehearsal(archive=archive, fake_sender=sender)
        try:
            attempt = runner.run_once(
                operation_id=operation_id,
                expected_plan_fingerprint=prepared.plan_fingerprint,
                expected_manifest_fingerprint=prepared.manifest_fingerprint,
                expected_location_id=location_id,
                expected_review_fingerprint=risk.reviewed_fingerprint,
                readback_port=readback,
                transport=transport,
            )
            decision = service.decision(operation_id=operation_id)
        except Exception:
            # If journaling/response storage fails, never claim a successful
            # dispatch or attempt a second send.
            return ConsolidatedResult(
                ConsolidatedStatus.INTEGRATION_BLOCKED,
                fake_send_calls=transport.calls,
                inventory_queries=pinned.inventory_reads + fence.read_queries,
                **{k: v for k, v in base.items() if k != "inventory_queries"},
            )
        base["inventory_queries"] = pinned.inventory_reads + fence.read_queries
        mapping = {
            RehearsalStatus.FAKE_ACK_NEEDS_READBACK: ConsolidatedStatus.FAKE_ACK_NEEDS_READBACK,
            RehearsalStatus.FAKE_USER_ERRORS: ConsolidatedStatus.FAKE_USER_ERRORS,
            RehearsalStatus.FAKE_UNKNOWN: ConsolidatedStatus.FAKE_UNKNOWN,
        }
        status = mapping.get(attempt.status, ConsolidatedStatus.REVIEW_BLOCKED)
        return ConsolidatedResult(
            status, fake_send_calls=transport.calls,
            journal_events=decision.event_count, recovery_state=decision.state.value,
            **base,
        )
