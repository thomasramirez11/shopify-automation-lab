"""V2.8B/12: one end-to-end batch handoff, with a strictly FAKE sender.

Default: entirely offline. Optional --real-readonly: authenticates to the
pinned Shopify shop and reads inventory, but NEVER sends a mutation and NEVER
writes to the project's SQLite database. The durable rehearsal DB is temporary.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from supplier.batch.live_consolidated_rehearsal import (  # noqa: E402
    ConsolidatedStatus, rehearse_consolidated_batch,
)
from supplier.batch.live_fake_sender import ScriptedFakeShopifyTransport  # noqa: E402
from supplier.batch.live_risk_budget import ControlledTestBudget  # noqa: E402

# Verified explicitly in the user's previous authenticated read-only reports.
# No credentials or tokens are stored here. These are TEST-ONLY target pins.
PINNED_SHOP = "gid://shopify/Shop/102740558196"
PINNED_DOMAIN = "cpmczv-rh.myshopify.com"
PINNED_LOCATION = "gid://shopify/Location/119691084148"
PINNED_TARGETS = (
    ("AUTO-Cap-001", "gid://shopify/InventoryItem/57048990908788"),
    ("AUTO-shirt-L", "gid://shopify/InventoryItem/57048989368692"),
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Unified safe two-item batch rehearsal; NO LIVE WRITES")
    parser.add_argument("--real-readonly", action="store_true",
                        help="Use the real Shopify connection for READ-ONLY inspection")
    parser.add_argument("--approve-manifest", default=None,
                        help="Fresh manifest SHA-256 printed by the read-only prepare step")
    args = parser.parse_args(argv)

    print("SHOPIFY AUTOMATION LAB — V2.8B/12 CONSOLIDATED BATCH HANDOFF")
    print("LIVE SHOPIFY MUTATIONS: HARD DISABLED")
    print("DURABLE JOURNAL: ISOLATED TEMPORARY SQLITE ONLY")
    print("SOURCE: CONTROLLED_TEST_SYNTHETIC (NOT A VERIFIED SUPPLIER FEED)")
    if args.real_readonly:
        from scripts.supplier_live_batch_preflight import build_client, build_read_only_candidate
        from supplier.batch.approval import evaluate_batch_approval
        from supplier.execution.shopify_adapter import SQLiteInventoryTargetResolver

        plan, manifest = build_read_only_candidate()
        print("MANIFEST FINGERPRINT:", manifest.manifest_fingerprint)
        approval = evaluate_batch_approval(
            plan=plan, manifest=manifest,
            approved_manifest_fingerprint=args.approve_manifest,
        )
        if not approval.can_execute:
            print("PREPARE ONLY — no network, no project SQLite writes")
            print("RE-RUN WITH: --real-readonly --approve-manifest", manifest.manifest_fingerprint)
            return 0
        client = build_client()
        shop_id, location_id = PINNED_SHOP, PINNED_LOCATION
        resolver = SQLiteInventoryTargetResolver(location_id=location_id)
        budget = ControlledTestBudget(
            store_domain=PINNED_DOMAIN, location_id=location_id,
            sku_inventory_items=PINNED_TARGETS,
        )
        mode = "REAL SHOPIFY READS + FAKE MUTATION"
    else:
        from scripts.supplier_pinned_shop_readonly_demo import (
            FakeShopify, Resolver, build, SHOP, SHOP_ID, LOCATION,
        )
        plan, manifest, approval = build()
        client = FakeShopify()
        resolver = Resolver()
        shop_id, location_id = SHOP_ID, LOCATION
        budget = ControlledTestBudget(
            store_domain=SHOP, location_id=location_id,
            sku_inventory_items=(
                ("AUTO-1001", "gid://shopify/InventoryItem/1001"),
                ("AUTO-1002", "gid://shopify/InventoryItem/1002"),
            ),
        )
        mode = "OFFLINE SYNTHETIC"

    print("MODE:", mode)
    # Timeout tests that, after a durable fake DISPATCH_ARMED event, outcome is
    # always uncertain and automatic replay remains disabled. This does NOT
    # use ShopifyClient.graphql for the mutation under any circumstances.
    fake_transport = ScriptedFakeShopifyTransport(TimeoutError("synthetic network loss"))
    result = rehearse_consolidated_batch(
        client=client, expected_shop_id=shop_id, location_id=location_id,
        plan=plan, manifest=manifest, approval_report=approval,
        target_resolver=resolver, budget=budget,
        proposal_source="CONTROLLED_TEST_SYNTHETIC", transport=fake_transport,
    )
    print("STATUS:", result.status.value)
    print("OPERATION ID:", result.operation_id or "NOT PREPARED")
    print("PINNED SHOP:", result.shop_id or "BLOCKED")
    print("PINNED REVIEW:", result.pinned_status)
    print("RISK ASSESSMENT:", result.risk_status)
    print("SHOP IDENTITY QUERIES:", result.shop_identity_queries)
    print("INVENTORY READ QUERIES:", result.inventory_queries)
    print("FAKE SEND CALLS:", result.fake_send_calls)
    print("DISPATCH JOURNAL EVENTS (TEMP DB):", result.journal_events)
    print("RECOVERY STATE:", result.recovery_state)
    print("AUTO RETRY ALLOWED:", result.automatic_retry_allowed)
    print("LIVE SHOPIFY WRITES: 0")
    print("PROJECT SQLITE WRITES: 0")
    if result.status is not ConsolidatedStatus.FAKE_UNKNOWN:
        print("RESULT: BLOCKED OR UNEXPECTED — NO LIVE DISPATCH")
        return 2
    if result.fake_send_calls != 1 or not result.journal_events:
        print("RESULT: MISSING FAKE DISPATCH EVIDENCE")
        return 2
    print("RESULT: PINNED READ-ONLY REVIEW → ATOMIC TEMPORARY INTENT → RISK CHECK"
          " → DURABLE FAKE DISPATCH VERIFIED — LIVE SENDER DISABLED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
