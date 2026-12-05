"""Review a saved V2.8B/13 operation; optionally send ONE real Shopify batch.

DEFAULT MODE IS READ-ONLY. This script never creates a new operation. Live mutation
requires deliberate CLI consent AND the process-local environment kill switch.

This is a single-store, controlled TEST operator command, NOT multi-user
operator authentication or an unattended supplier-sync scheduler.
"""
from __future__ import annotations

import argparse
import hmac
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.supplier_batch_live_prepare import (  # noqa: E402
    DATABASE, PINNED_SHOP, PINNED_DOMAIN, PINNED_LOCATION, PINNED_TARGETS,
    build_client, connection_factory,
)
from supplier.batch.live_controlled_batch_sender import (  # noqa: E402
    ControlledRealBatchSender, make_local_confirmation,
)
from supplier.batch.live_intent_repository import SupplierLiveBatchIntentRepository  # noqa: E402
from supplier.batch.live_readonly_archive import ReadOnlyRecoveryArchive  # noqa: E402
from supplier.batch.live_readonly_query_fence import ReadOnlyShopifyQueryFence  # noqa: E402
from supplier.batch.live_real_receipt_repository import SupplierLiveBatchRealReceiptRepository  # noqa: E402
from supplier.batch.live_recovery_repository import SupplierLiveBatchRecoveryRepository  # noqa: E402
from supplier.batch.live_recovery_service import SupplierLiveBatchRecoveryService  # noqa: E402
from supplier.batch.live_risk_budget import (  # noqa: E402
    ControlledTestBudget, RiskStatus, assess_test_operation,
)
from supplier.batch.live_store_identity import ShopifyStoreIdentityReadOnly  # noqa: E402
from supplier.execution.readback import ShopifyInventoryReadbackAdapter  # noqa: E402


def _budget() -> ControlledTestBudget:
    # This exact scope is our previously verified synthetic, controlled store test.
    return ControlledTestBudget(
        store_domain=PINNED_DOMAIN,
        location_id=PINNED_LOCATION,
        sku_inventory_items=PINNED_TARGETS,
    )


def _review_saved(operation_id: str, client):
    """Return only verified, approved, never-dispatched, fresh-read evidence."""
    archive = ReadOnlyRecoveryArchive(DATABASE)
    snapshot, events = archive.load_verified(operation_id)
    payload = snapshot.payload
    print("SAVED OPERATION:", operation_id)
    print("DISPATCH JOURNAL EVENTS:", len(events))
    print("MANIFEST FINGERPRINT:", payload["manifest_fingerprint"])
    print("PLAN FINGERPRINT:", payload["plan_fingerprint"])
    print("STORE PIN:", PINNED_SHOP)
    print("LOCATION PIN:", PINNED_LOCATION)
    for sku, mutation in zip(payload["skus"], payload["variables"]["input"]["quantities"]):
        print(f"  {sku}: {mutation['changeFromQuantity']} -> {mutation['quantity']}")
    if events:
        print("REVIEW RESULT: BLOCKED — a dispatch may have occurred. No retry.")
        return None

    # The shop identity must come from the authenticated Shopify API, not
    # a command-line claim or the saved request alone.
    identity = ShopifyStoreIdentityReadOnly(client).read()
    if identity.shop_id != PINNED_SHOP or identity.domain != PINNED_DOMAIN:
        print("REVIEW RESULT: BLOCKED — authenticated Shopify store mismatch")
        return None

    budget = _budget()
    readback = ShopifyInventoryReadbackAdapter(ReadOnlyShopifyQueryFence(client))
    risk = assess_test_operation(
        archive=archive,
        operation_id=operation_id,
        expected_plan_fingerprint=payload["plan_fingerprint"],
        expected_manifest_fingerprint=payload["manifest_fingerprint"],
        observed_store_domain=identity.domain,
        proposal_source="CONTROLLED_TEST_SYNTHETIC",
        budget=budget,
        readback_port=readback,
    )
    print("FRESH RISK STATUS:", risk.status.value)
    print("FRESH INVENTORY READS:", risk.successful_inventory_reads)
    if risk.status is not RiskStatus.REVIEW_OK_FOR_FURTHER_DESIGN or not risk.reviewed_fingerprint:
        print("REVIEW RESULT: BLOCKED — risk or inventory drift")
        return None
    print("REVIEW FINGERPRINT:", risk.reviewed_fingerprint)
    # The real sender independently verifies shop identity, inventory, review
    # fingerprint and dispatch journal again immediately prior to arming.
    print("REVIEW RESULT: READY FOR HUMAN DECISION — NOT A WRITE AUTHORIZATION")
    return archive, snapshot, budget, risk


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Review saved two-item live operation (read-only by default)")
    parser.add_argument("--operation-id", required=True, help="Previously saved canonical UUIDv4")
    parser.add_argument("--execute", action="store_true", help="Request ONE real Shopify mutation attempt")
    parser.add_argument("--review-fingerprint", help="Exact current review fingerprint for an execution")
    parser.add_argument("--confirm", help="Exact local operation-bound human confirmation phrase")
    parser.add_argument("--accept-live-risk", action="store_true",
                        help="Explicitly acknowledge that Shopify inventory may be changed")
    args = parser.parse_args(argv)
    print("SHOPIFY AUTOMATION LAB — V2.8B ONE-SHOT SAVED BATCH")
    print("MODE:", "REQUEST REAL LIVE ATTEMPT" if args.execute else "READ ONLY — NO SQLITE WRITES")
    print("SOURCE: CONTROLLED_TEST_SYNTHETIC — NOT VERIFIED SUPPLIER FEED")

    # Gate before even initializing a client: a partial/mistyped execute command
    # cannot accidentally arm an operation.
    if args.execute:
        if (os.environ.get("SUPPLIER_SYNC_LIVE_WRITES") != "true"
                or not args.accept_live_risk
                or not args.review_fingerprint or not args.confirm):
            print("RESULT: BLOCKED — live kill switch and all explicit consent fields required")
            return 2
    elif args.review_fingerprint or args.confirm or args.accept_live_risk:
        print("RESULT: BLOCKED — execute-only arguments are not valid in read-only mode")
        return 2

    try:
        client = build_client()
        result = _review_saved(args.operation_id, client)
        if result is None:
            return 2
        archive, snapshot, budget, risk = result
        if not args.execute:
            print("LIVE SHOPIFY WRITES: 0")
            print("RESULT: READ-ONLY REVIEW COMPLETE — LIVE MUTATIONS DISABLED")
            return 0

        # A shell-invoked --execute flag is still not evidence of authenticated
        # operator identity. This is a controlled, single-user test authorization.
        if not hmac.compare_digest(args.review_fingerprint, risk.reviewed_fingerprint):
            print("RESULT: BLOCKED — review fingerprint changed or incorrect")
            return 2
        expected = make_local_confirmation(
            operation_id=args.operation_id,
            review_fingerprint=risk.reviewed_fingerprint,
            budget=budget,
        )
        if not hmac.compare_digest(args.confirm, expected):
            print("RESULT: BLOCKED — consent phrase mismatch")
            return 2

        # Instantiate all repositories from EXACTLY the same connection factory,
        # preserving the existing durable transaction and crash/restart policy.
        factory = connection_factory()
        recovery_service = SupplierLiveBatchRecoveryService(
            intent_repository=SupplierLiveBatchIntentRepository(connection_factory=factory),
            recovery_repository=SupplierLiveBatchRecoveryRepository(connection_factory=factory),
        )
        sender = ControlledRealBatchSender(
            client=client, archive=archive, recovery_service=recovery_service,
            real_receipts=SupplierLiveBatchRealReceiptRepository(connection_factory=factory),
        )
        outcome = sender.send_once(
            operation_id=args.operation_id,
            expected_shop_id=PINNED_SHOP,
            expected_plan_fingerprint=snapshot.payload["plan_fingerprint"],
            expected_manifest_fingerprint=snapshot.payload["manifest_fingerprint"],
            expected_review_fingerprint=args.review_fingerprint,
            budget=budget,
            operator_confirmation=args.confirm,
            proposal_source="CONTROLLED_TEST_SYNTHETIC",
            live_writes_enabled=True,
        )
        print("ATTEMPT STATUS:", outcome.status.value)
        print("REASON CODE:", outcome.reason_code)
        print("MUTATION NETWORK ATTEMPTS:", outcome.network_mutation_attempts)
        print("RECOVERY STATE:", outcome.recovery_state)
        print("AUTOMATIC RETRY ALLOWED:", outcome.automatic_retry_allowed)
        print("FINAL INVENTORY VERIFIED BY RESPONSE:", outcome.inventory_verified_by_mutation_response)
        print("NEXT: human-supervised Shopify readback and V1 reconciliation; NEVER blindly retry")
        return 0 if outcome.network_mutation_attempts == 1 else 2
    except Exception as exc:
        # Keep user-facing errors sanitized; no token, raw GraphQL response, or
        # secrets. After an uncertain attempt, inspect the journal before ANY action.
        print("RESULT: BLOCKED OR NEEDS INVESTIGATION —", type(exc).__name__)
        print("DO NOT RETRY if a dispatch event exists. Inspect recovery journal first.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
