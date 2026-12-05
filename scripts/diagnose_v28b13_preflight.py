"""One-off V2.8B/13 diagnostic. Authenticated Shopify READS ONLY.

This reproduces the existing shop-pinned inspection in distinct stages so a
masked PREFLIGHT_BLOCKED result can be investigated without revealing raw
Shopify errors, making inventory changes, or writing to the project SQLite DB.

Run from project root:
    python scripts/diagnose_v28b13_preflight.py --approve-manifest <fresh fingerprint>

Remove this one-off script after resolving the issue.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.supplier_batch_consolidated_rehearsal import (  # noqa: E402
    PINNED_DOMAIN, PINNED_LOCATION, PINNED_SHOP,
)
from scripts.supplier_live_batch_preflight import (  # noqa: E402
    build_client, build_read_only_candidate,
)
from supplier.batch.approval import evaluate_batch_approval  # noqa: E402
from supplier.batch.live_pinned_readonly_controller import PinnedReadOnlySession  # noqa: E402
from supplier.batch.live_preflight_bridge import prepare_from_fresh_preflight  # noqa: E402
from supplier.batch.live_readonly_inspection import (  # noqa: E402
    InspectionStatus, inspect_fresh_candidate,
)
from supplier.batch.live_readonly_query_fence import ReadOnlyQueryRejected  # noqa: E402
from supplier.batch.live_request_contract import ContractRejected  # noqa: E402
from supplier.batch.models import BatchSafetyError  # noqa: E402
from supplier.execution.models import SupplierExecutionError  # noqa: E402
from supplier.execution.readback import ShopifyInventoryReadbackAdapter  # noqa: E402
from supplier.execution.shopify_adapter import SQLiteInventoryTargetResolver  # noqa: E402
from supplier.preflight.models import BatchPreflightError  # noqa: E402


def safe_reason(exc: Exception) -> str:
    """Only use locally-authored validation messages, never raw network errors."""
    if isinstance(exc, ContractRejected):
        return f"CONTRACT_REJECTED: {exc}"
    if isinstance(exc, ReadOnlyQueryRejected):
        return f"QUERY_FENCE_REJECTED: {exc}"
    if isinstance(exc, (BatchPreflightError, BatchSafetyError)):
        return f"BATCH_VALIDATION_REJECTED: {exc}"
    if isinstance(exc, SupplierExecutionError):
        return f"INVENTORY_READBACK_REJECTED: {exc}"
    if isinstance(exc, sqlite3.Error):
        return "SQLITE_READ_ERROR (details hidden)"
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return "NETWORK_UNAVAILABLE (details hidden)"
    return f"UNCLASSIFIED_EXCEPTION: {type(exc).__name__} (details hidden)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diagnose V2.8B/13 preflight without any writes")
    parser.add_argument("--approve-manifest", required=True, help="Fingerprint from the current prepare output")
    args = parser.parse_args(argv)

    print("SHOPIFY AUTOMATION LAB — V2.8B/13 TARGETED READ-ONLY DIAGNOSIS")
    print("SHOPIFY MUTATIONS: HARD DISABLED | DATABASE WRITES: 0")
    plan, manifest = build_read_only_candidate()
    print("CURRENT MANIFEST:", manifest.manifest_fingerprint)
    approval = evaluate_batch_approval(
        plan=plan, manifest=manifest, approved_manifest_fingerprint=args.approve_manifest,
    )
    if not approval.can_execute:
        print("RESULT: APPROVAL_REQUIRED — fingerprint must match current manifest")
        return 2

    session = None
    stage = "AUTHENTICATION"
    try:
        client = build_client()
        stage = "SHOP_IDENTITY_BEFORE"
        session = PinnedReadOnlySession(client, expected_shop_id=PINNED_SHOP)
        shop = session.verify_shop_before()
        if shop.domain != PINNED_DOMAIN:
            print("RESULT: BLOCKED — PINNED_DOMAIN_MISMATCH")
            return 2
        print("SHOP IDENTITY: MATCH")

        stage = "PREFLIGHT_BRIDGE"
        port = ShopifyInventoryReadbackAdapter(session)
        prepared = prepare_from_fresh_preflight(
            plan=plan, manifest=manifest, approval_report=approval,
            target_resolver=SQLiteInventoryTargetResolver(location_id=PINNED_LOCATION),
            readback_port=port, expected_location_id=PINNED_LOCATION,
        )
        print("PREFLIGHT BRIDGE: READY")

        stage = "SECOND_INVENTORY_READ"
        inspection = inspect_fresh_candidate(prepared, readback_port=port)
        if (inspection.status is not InspectionStatus.BASELINES_MATCH
                or not inspection.can_continue_to_operator_review):
            print("RESULT: BLOCKED — SECOND_INVENTORY_READ_STATUS", inspection.status.value)
            return 2
        print("SECOND INVENTORY READ: BASELINES_MATCH")

        stage = "SHOP_IDENTITY_AFTER"
        session.verify_shop_after()
        print("FINAL SHOP IDENTITY: MATCH")

        print("RESULT: ALL_READ_ONLY_STAGES_PASSED")
        print("NEXT: retry the original prepare-only command, without --save-prepared")
        return 0
    except Exception as exc:
        print("FAILED STAGE:", stage)
        print("SAFE REASON:", safe_reason(exc))
        print("RESULT: BLOCKED — NO PREPARATION OR EXECUTION")
        return 2
    finally:
        print("SHOP IDENTITY READS:", session.identity_reads if session else 0)
        print("INVENTORY READ ATTEMPTS:", session.inventory_reads if session else 0)
        print("LIVE SHOPIFY WRITES: 0")
        print("PROJECT SQLITE WRITES: 0")


if __name__ == "__main__":
    raise SystemExit(main())
