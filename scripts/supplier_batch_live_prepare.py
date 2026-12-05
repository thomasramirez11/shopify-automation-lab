"""V2.8B/13 real Shopify two-item PREPARE/REVIEW ONLY.

Authenticates and reads inventory. With --save-prepared, persists the exact
immutable two-item request in its own ignored SQLite .db file. NO --execute
option intentionally: mutation authorization comes only after human review.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.supplier_batch_consolidated_rehearsal import (  # noqa: E402
    PINNED_DOMAIN, PINNED_LOCATION, PINNED_SHOP, PINNED_TARGETS,
)
from scripts.supplier_live_batch_preflight import (  # noqa: E402
    build_client, build_read_only_candidate,
)
from supplier.batch.approval import evaluate_batch_approval  # noqa: E402
from supplier.batch.live_pinned_readonly_controller import (  # noqa: E402
    PinnedReadOnlyStatus, inspect_pinned_live_candidate,
)
from supplier.batch.live_intent_repository import SupplierLiveBatchIntentRepository  # noqa: E402
from supplier.batch.live_recovery_repository import SupplierLiveBatchRecoveryRepository  # noqa: E402
from supplier.batch.live_recovery_service import SupplierLiveBatchRecoveryService  # noqa: E402
from supplier.batch.live_risk_budget import (  # noqa: E402
    ControlledTestBudget, RiskStatus, assess_test_operation,
)
from supplier.batch.live_readonly_archive import ReadOnlyRecoveryArchive  # noqa: E402
from supplier.batch.live_readonly_query_fence import ReadOnlyShopifyQueryFence  # noqa: E402
from supplier.batch.live_controlled_batch_sender import make_local_confirmation  # noqa: E402
from supplier.execution.readback import ShopifyInventoryReadbackAdapter  # noqa: E402
from supplier.execution.shopify_adapter import SQLiteInventoryTargetResolver  # noqa: E402

DATABASE = ROOT / "data" / "supplier_live_two_item_operations.db"


def connection_factory():
    @contextmanager
    def create():
        db = sqlite3.connect(DATABASE, timeout=15.0)
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
    return create


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pinned real Shopify preparation; inventory WRITE DISABLED")
    parser.add_argument("--approve-manifest", default=None,
                        help="Fresh manifest SHA-256 from a previous prepare-only run")
    parser.add_argument("--save-prepared", action="store_true",
                        help="Save exact validated intent into a separate durable .db (no mutation)")
    args = parser.parse_args(argv)
    print("SHOPIFY AUTOMATION LAB — V2.8B/13 CONTROLLED TWO-ITEM PREPARATION")
    print("MODE: REAL SHOPIFY READ-ONLY + DURABLE PREPARATION")
    print("REAL SHOPIFY MUTATIONS: HARD DISABLED IN THIS CLI")
    print("PROPOSAL: SYNTHETIC CONTROLLED STORE TEST, NOT VERIFIED SUPPLIER FEED")

    plan, manifest = build_read_only_candidate()
    print("MANIFEST FINGERPRINT:", manifest.manifest_fingerprint)
    approval = evaluate_batch_approval(
        plan=plan, manifest=manifest,
        approved_manifest_fingerprint=args.approve_manifest,
    )
    if not approval.can_execute:
        print("PREPARE ONLY — zero Shopify calls or project database writes")
        print("NEXT: rerun with --approve-manifest", manifest.manifest_fingerprint)
        return 0

    client = build_client()
    pinned = inspect_pinned_live_candidate(
        client=client, expected_shop_id=PINNED_SHOP,
        expected_location_id=PINNED_LOCATION,
        plan=plan, manifest=manifest, approval_report=approval,
        target_resolver=SQLiteInventoryTargetResolver(location_id=PINNED_LOCATION),
    )
    print("PINNED READ STATUS:", pinned.status.value)
    if (pinned.status is not PinnedReadOnlyStatus.BASELINES_MATCH
            or pinned.shop_domain != PINNED_DOMAIN
            or pinned.prepared_batch is None):
        print("RESULT: BLOCKED — no execution or durable preparation")
        return 2
    for sku, old, current, new in pinned.inspected_items:
        print(f"  {sku}: approved={old} observed={current} proposed={new}")
    if not args.save_prepared:
        print("RESULT: REAL READ-ONLY REVIEW PASSED. Use --save-prepared to persist intent.")
        print("SHOPIFY MUTATIONS: 0 | PROJECT SQLITE WRITES: 0")
        return 0

    # The on-disk file is durable between terminal sessions and explicitly
    # separate from the existing V1 SQLite database.
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    factory = connection_factory()
    service = SupplierLiveBatchRecoveryService(
        intent_repository=SupplierLiveBatchIntentRepository(connection_factory=factory),
        recovery_repository=SupplierLiveBatchRecoveryRepository(connection_factory=factory),
    )
    try:
        service.prepare(pinned.prepared_batch)
        archive = ReadOnlyRecoveryArchive(DATABASE)
        fence = ReadOnlyShopifyQueryFence(client)
        policy = ControlledTestBudget(
            store_domain=PINNED_DOMAIN, location_id=PINNED_LOCATION,
            sku_inventory_items=PINNED_TARGETS,
        )
        risk = assess_test_operation(
            archive=archive, operation_id=pinned.prepared_batch.preview.operation_id,
            expected_plan_fingerprint=pinned.prepared_batch.plan_fingerprint,
            expected_manifest_fingerprint=pinned.prepared_batch.manifest_fingerprint,
            observed_store_domain=pinned.shop_domain,
            proposal_source="CONTROLLED_TEST_SYNTHETIC", budget=policy,
            readback_port=ShopifyInventoryReadbackAdapter(fence),
        )
    except Exception:
        print("RESULT: PERSISTENCE OR REVIEW BLOCKED. DO NOT EXECUTE OR RETRY OLD OPERATION.")
        return 2
    print("DURABLE OPERATION ID:", pinned.prepared_batch.preview.operation_id)
    print("RISK STATUS:", risk.status.value)
    if risk.status is RiskStatus.REVIEW_OK_FOR_FURTHER_DESIGN and risk.reviewed_fingerprint:
        print("REVIEW FINGERPRINT:", risk.reviewed_fingerprint)
        print("LOCAL CONSENT PHRASE FOR LATER MANUAL REVIEW:")
        print(make_local_confirmation(
            operation_id=pinned.prepared_batch.preview.operation_id,
            review_fingerprint=risk.reviewed_fingerprint, budget=policy,
        ))
        print("PREPARATION STORED. LIVE DISPATCH NOT AVAILABLE IN THIS SCRIPT.")
        return 0
    print("RESULT: REVIEW BLOCKED. NO SHOPIFY WRITE.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
