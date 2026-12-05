"""V2.8B/13: guarded REAL two-item Shopify mutation integration.

This is the *actual Shopify GraphQL mutation path*, not a scripted fake.
It is intentionally NOT exposed by this checkpoint's CLI: the user must first
review a durable prepared operation, then separately authorize a live trial.

Safety boundaries:
  - exact authenticated shop, source policy, two mapped inventory targets
  - saved immutable request + two fresh inventory reads + review fingerprint
  - explicit local opt-in AND environment kill-switch (not operator identity)
  - one durable dispatch arm BEFORE the one and only GraphQL mutation request
  - sanitized, immutable receipt and independent post-write readback
  - no automatic retries, including known errors, timeouts, or matching readback
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from enum import Enum
from typing import Any

from supplier.batch.live_readonly_archive import ReadOnlyRecoveryArchive
from supplier.batch.live_readonly_query_fence import ReadOnlyShopifyQueryFence
from supplier.batch.live_recovery_models import RecoveryConflict
from supplier.batch.live_recovery_service import SupplierLiveBatchRecoveryService
from supplier.batch.live_response_policy import (
    ResponseAssessment, SimulatedResponseStatus, classify_shopify_response,
)
from supplier.batch.live_real_receipt_repository import SupplierLiveBatchRealReceiptRepository
from supplier.batch.live_risk_budget import ControlledTestBudget, RiskStatus, assess_test_operation
from supplier.batch.live_store_identity import ShopifyStoreIdentityReadOnly
from supplier.execution.readback import ShopifyInventoryReadbackAdapter


class LiveAttemptStatus(str, Enum):
    BLOCKED = "BLOCKED"
    ACKNOWLEDGED_NEEDS_RECONCILIATION = "ACKNOWLEDGED_NEEDS_RECONCILIATION"
    USER_ERRORS_REQUIRE_RECONCILIATION = "USER_ERRORS_REQUIRE_RECONCILIATION"
    UNKNOWN_REQUIRES_RECONCILIATION = "UNKNOWN_REQUIRES_RECONCILIATION"
    RECORDING_FAILED_REQUIRES_RECONCILIATION = "RECORDING_FAILED_REQUIRES_RECONCILIATION"


@dataclass(frozen=True, slots=True)
class LiveBatchAttempt:
    operation_id: str
    status: LiveAttemptStatus
    reason_code: str
    network_mutation_attempts: int = 0
    recovery_state: str | None = None
    automatic_retry_allowed: bool = False
    inventory_verified_by_mutation_response: bool = False
    requires_human_review: bool = True


def make_local_confirmation(*, operation_id: str, review_fingerprint: str,
                            budget: ControlledTestBudget) -> str:
    """Human-readable local consent phrase; not user authentication.

    Only print it in a PREPARE or INSPECT flow after showing the exact items.
    """
    if (not isinstance(review_fingerprint, str) or len(review_fingerprint) != 64
            or any(c not in "0123456789abcdef" for c in review_fingerprint)
            or not isinstance(operation_id, str) or len(operation_id) != 36):
        raise RecoveryConflict("invalid reviewed operation identity")
    if type(budget) is not ControlledTestBudget:
        raise RecoveryConflict("controlled test risk budget is required")
    # Include the full scope of the human-reviewed change in the phrase.
    bound = json.dumps({
        "operation_id": operation_id, "review": review_fingerprint,
        "shop": budget.store_domain, "location": budget.location_id,
        "items": budget.sku_inventory_items,
        "limits": (budget.max_delta_per_item, budget.max_total_delta,
                   budget.max_target_quantity),
    }, sort_keys=True, separators=(",", ":"))
    scope_hash = hashlib.sha256(bound.encode("utf-8")).hexdigest()[:16]
    return f"LIVE-TWO-ITEMS-{operation_id}-{scope_hash}"


class ControlledRealBatchSender:
    """One mutation attempt, no replay. A positive response is not verification."""

    def __init__(self, *, client: Any, archive: ReadOnlyRecoveryArchive,
                 recovery_service: SupplierLiveBatchRecoveryService,
                 real_receipts: SupplierLiveBatchRealReceiptRepository) -> None:
        if (type(archive) is not ReadOnlyRecoveryArchive
                or type(recovery_service) is not SupplierLiveBatchRecoveryService
                or type(real_receipts) is not SupplierLiveBatchRealReceiptRepository
                or not callable(getattr(client, "graphql", None))):
            raise RecoveryConflict("trusted archive, recovery service and GraphQL client are required")
        factory = recovery_service._recovery._connection_factory
        if (recovery_service._intents._connection_factory is not factory
                or real_receipts._connection_factory is not factory):
            raise RecoveryConflict("intent, recovery and receipt must use one durable database")
        self._client = client
        self._archive = archive
        self._service = recovery_service
        self._receipts = real_receipts

    def send_once(self, *, operation_id: str, expected_shop_id: str,
                  expected_plan_fingerprint: str, expected_manifest_fingerprint: str,
                  expected_review_fingerprint: str, budget: ControlledTestBudget,
                  operator_confirmation: str,
                  proposal_source: str = "CONTROLLED_TEST_SYNTHETIC",
                  live_writes_enabled: bool = False) -> LiveBatchAttempt:
        """Attempt exactly one REAL network mutation after strict local checks.

        The operator's exact phrase is local explicit consent, NOT proof of
        authenticated identity. Production multi-user auth remains later work.
        """
        def deny(reason: str) -> LiveBatchAttempt:
            return LiveBatchAttempt(str(operation_id), LiveAttemptStatus.BLOCKED, reason)

        if (live_writes_enabled is not True
                or os.environ.get("SUPPLIER_SYNC_LIVE_WRITES") != "true"):
            return deny("LIVE_WRITE_KILL_SWITCH_OFF")
        if type(budget) is not ControlledTestBudget or proposal_source != "CONTROLLED_TEST_SYNTHETIC":
            return deny("UNTRUSTED_PROPOSAL_SOURCE")
        try:
            expected_confirmation = make_local_confirmation(
                operation_id=operation_id, review_fingerprint=expected_review_fingerprint,
                budget=budget,
            )
            if (not isinstance(operator_confirmation, str)
                    or not hmac.compare_digest(operator_confirmation, expected_confirmation)):
                return deny("LOCAL_OPERATOR_CONFIRMATION_MISMATCH")
        except (ValueError, RecoveryConflict, TypeError):
            return deny("INVALID_LOCAL_OPERATOR_CONFIRMATION")

        # 1: Authenticated shop identity is derived from configured ShopifyClient.
        try:
            identity_reader = ShopifyStoreIdentityReadOnly(self._client)
            identity = identity_reader.read()
            if (not hmac.compare_digest(identity.shop_id, expected_shop_id)
                    or not hmac.compare_digest(identity.domain, budget.store_domain)):
                return deny("AUTHENTICATED_SHOP_MISMATCH")
        except Exception:
            return deny("AUTHENTICATED_SHOP_UNAVAILABLE")

        # 2: Compare read-only verified snapshot with the SAME durable DB used
        # for arming and responses. Never send if an event already exists.
        try:
            snapshot, events = self._archive.load_verified(operation_id)
            saved_snapshot = self._service._recovery.load_snapshot(operation_id)
            if (events or snapshot.payload_sha256 != saved_snapshot.payload_sha256
                    or snapshot.request_digest != saved_snapshot.request_digest
                    or snapshot.payload != saved_snapshot.payload):
                return deny("SAVED_OPERATION_MISMATCH_OR_ALREADY_DISPATCHED")
            fence = ReadOnlyShopifyQueryFence(self._client)
            readback = ShopifyInventoryReadbackAdapter(fence)
            risk = assess_test_operation(
                archive=self._archive, operation_id=operation_id,
                expected_plan_fingerprint=expected_plan_fingerprint,
                expected_manifest_fingerprint=expected_manifest_fingerprint,
                observed_store_domain=identity.domain, proposal_source=proposal_source,
                budget=budget, readback_port=readback,
            )
            if (risk.status is not RiskStatus.REVIEW_OK_FOR_FURTHER_DESIGN
                    or risk.reviewed_fingerprint is None
                    or not hmac.compare_digest(risk.reviewed_fingerprint, expected_review_fingerprint)
                    or risk.successful_inventory_reads != 2):
                return deny("RISK_OR_FRESH_REVIEW_BLOCKED")
            # One final identity read before arming. CAS remains the last
            # concurrency barrier if an item changes between read and write.
            second = identity_reader.read()
            if second != identity:
                return deny("SHOP_IDENTITY_CHANGED_DURING_REVIEW")
            # Re-load the snapshot and check history again immediately pre-arm.
            final_snapshot, final_events = self._archive.load_verified(operation_id)
            if (final_events or final_snapshot.payload_sha256 != snapshot.payload_sha256):
                return deny("SNAPSHOT_OR_DISPATCH_CHANGED")
        except Exception:
            return deny("FRESH_PRE_SEND_VALIDATION_FAILED")

        # 3: Durable atomic DISPATCH_ARMED must succeed before network I/O.
        try:
            self._service.arm_dispatch(
                operation_id=operation_id, request_digest=final_snapshot.request_digest,
            )
        except Exception:
            return deny("DISPATCH_ARM_FAILED_OR_ALREADY_ARMED")

        # Once armed, EVERYTHING is treated as potentially applied even if the
        # HTTP call raises. We do not auto-retry with the same/new UUID.
        expected_reference_uri = final_snapshot.payload["variables"]["input"]["referenceDocumentUri"]
        try:
            raw_response = self._client.graphql(
                final_snapshot.payload["query"],
                final_snapshot.payload["variables"],
            )
        except Exception:
            assessment = ResponseAssessment(
                SimulatedResponseStatus.UNKNOWN_REQUIRES_REVIEW,
                "TRANSPORT_EXCEPTION_OUTCOME_UNKNOWN",
            )
            try:
                self._service.note_outcome_unknown(operation_id=operation_id)
            except Exception:
                pass  # DISPATCH_ARMED remains authoritative; no retry.
        else:
            assessment = classify_shopify_response(
                raw_response, expected_reference_uri=expected_reference_uri,
            )

        # 4: Persist sanitized receipt (not raw API body or error text).
        try:
            self._receipts.record(
                recovery_repository=self._service._recovery,
                operation_id=operation_id, assessment=assessment,
            )
        except Exception:
            return LiveBatchAttempt(
                operation_id, LiveAttemptStatus.RECORDING_FAILED_REQUIRES_RECONCILIATION,
                "SANITIZED_REAL_RECEIPT_UNAVAILABLE", network_mutation_attempts=1,
            )

        # 5: Independent READ ONLY inventory observation for later V1
        # reconciliation. Even matching quantities don't prove attribution.
        try:
            self._service.observe_current_inventory(
                operation_id=operation_id,
                readback_port=ShopifyInventoryReadbackAdapter(
                    ReadOnlyShopifyQueryFence(self._client)),
            )
        except Exception:
            # DISPATCH_ARMED and immutable receipt still forbid a retry.
            pass
        try:
            state = self._service.decision(operation_id=operation_id).state.value
        except Exception:
            state = None
        status = {
            SimulatedResponseStatus.ACKNOWLEDGED_NEEDS_READBACK:
                LiveAttemptStatus.ACKNOWLEDGED_NEEDS_RECONCILIATION,
            SimulatedResponseStatus.USER_ERRORS_REQUIRE_REVIEW:
                LiveAttemptStatus.USER_ERRORS_REQUIRE_RECONCILIATION,
            SimulatedResponseStatus.UNKNOWN_REQUIRES_REVIEW:
                LiveAttemptStatus.UNKNOWN_REQUIRES_RECONCILIATION,
        }[assessment.status]
        return LiveBatchAttempt(
            operation_id, status, assessment.reason_code,
            network_mutation_attempts=1, recovery_state=state,
        )
