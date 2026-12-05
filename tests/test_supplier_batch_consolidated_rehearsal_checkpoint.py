"""V2.8B/12: real gate composition tested with strict, offline GraphQL fakes."""
from __future__ import annotations

from dataclasses import replace

import pytest

from supplier.batch.approval import evaluate_batch_approval
from supplier.batch.builder import build_batch_safety_manifest
from supplier.batch.live_consolidated_rehearsal import (
    ConsolidatedStatus, rehearse_consolidated_batch,
)
from supplier.batch.live_fake_sender import ScriptedFakeShopifyTransport
from supplier.batch.live_risk_budget import ControlledTestBudget
from supplier.batch.live_store_identity import SHOP_IDENTITY_QUERY
from supplier.batch.models import BatchSafetyPolicy
from supplier.decision.models import SupplierSyncDecision, SyncDecisionReason, SyncDecisionStatus
from supplier.execution.readback import INVENTORY_READBACK_QUERY
from supplier.execution.shopify_adapter import ShopifyInventoryTarget
from supplier.plan.builder import build_dry_run_sync_plan

SHOP_ID = "gid://shopify/Shop/12345"
SHOP_DOMAIN = "integration-test.myshopify.com"
LOC = "gid://shopify/Location/9001"


class FakeShopifyQueryClient:
    """A strict fake: any GraphQL mutation immediately fails this test."""
    store_domain = SHOP_DOMAIN

    def __init__(self, *, wrong_first=False, wrong_last=False, drift=None, timeout_at=None):
        self.wrong_first = wrong_first
        self.wrong_last = wrong_last
        self.drift = drift  # (item suffix, zero-based per-item read index)
        self.timeout_at = timeout_at
        self.calls = []
        self.identities = 0
        self.read_counts = {"1001": 0, "1002": 0}

    def graphql(self, query, variables):
        self.calls.append((query, variables))
        if len(self.calls) == self.timeout_at:
            raise TimeoutError("SENSITIVE_FAKE_NETWORK_ERROR")
        if query == SHOP_IDENTITY_QUERY:
            index = self.identities
            self.identities += 1
            gid = "gid://shopify/Shop/99999" if (index == 0 and self.wrong_first) or (index == 1 and self.wrong_last) else SHOP_ID
            return {"shop": {"id": gid, "myshopifyDomain": SHOP_DOMAIN}}
        assert query == INVENTORY_READBACK_QUERY, "A mutation reached the fake client"
        suffix = variables["inventoryItemId"].rsplit("/", 1)[-1]
        index = self.read_counts[suffix]
        self.read_counts[suffix] += 1
        value = {"1001": 25, "1002": 40}[suffix]
        if self.drift == (suffix, index):
            value -= 1
        return {"inventoryItem": {
            "id": variables["inventoryItemId"], "sku": f"AUTO-{suffix}",
            "tracked": True, "inventoryLevel": {
                "id": "gid://shopify/InventoryLevel/333", "isActive": True,
                "location": {"id": variables["locationId"], "name": "Test", "isActive": True},
                "quantities": [{"name": "available", "quantity": value}],
            },
        }}


class Resolver:
    def resolve(self, shopify_variant_id):
        suffix = shopify_variant_id.rsplit("/", 1)[-1]
        return ShopifyInventoryTarget(f"gid://shopify/InventoryItem/{suffix}", LOC)


def plan_manifest(approved=True):
    decisions = [SupplierSyncDecision(
        supplier_code="demo_supplier", supplier_sku=f"SUP-{suffix}",
        shopify_variant_id=f"gid://shopify/ProductVariant/{suffix}",
        shopify_sku=f"AUTO-{suffix}", status=SyncDecisionStatus.ELIGIBLE,
        reason=SyncDecisionReason.INVENTORY_MISMATCH_WITHIN_LIMIT,
        current_inventory_quantity=old, supplier_inventory_quantity=new,
        inventory_delta=new - old, proposed_inventory_quantity=new,
    ) for suffix, old, new in (("1001", 25, 26), ("1002", 40, 42))]
    plan = build_dry_run_sync_plan(decisions)
    manifest = build_batch_safety_manifest(plan=plan, policy=BatchSafetyPolicy())
    approval = evaluate_batch_approval(
        plan=plan, manifest=manifest,
        approved_manifest_fingerprint=manifest.manifest_fingerprint if approved else None,
    )
    return plan, manifest, approval


def budget():
    return ControlledTestBudget(
        store_domain=SHOP_DOMAIN, location_id=LOC,
        sku_inventory_items=(
            ("AUTO-1001", "gid://shopify/InventoryItem/1001"),
            ("AUTO-1002", "gid://shopify/InventoryItem/1002"),
        ),
    )


def ack_result(_):
    # A synthetic acknowledgment with correct reference document (from the
    # actual request snapshot). The real Shopify API is never contacted.
    raise AssertionError("not used")


def run(*, fake=None, approved=True, transport=None, **changes):
    plan, manifest, approval = plan_manifest(approved=approved)
    fake = fake or FakeShopifyQueryClient()
    transport = transport or ScriptedFakeShopifyTransport(TimeoutError("synthetic timeout"))
    kwargs = dict(
        client=fake, expected_shop_id=SHOP_ID, location_id=LOC,
        plan=plan, manifest=manifest, approval_report=approval,
        target_resolver=Resolver(), budget=budget(),
        proposal_source="CONTROLLED_TEST_SYNTHETIC", transport=transport,
    )
    kwargs.update(changes)
    return rehearse_consolidated_batch(**kwargs), fake, transport


def assert_safe(result):
    assert result.live_execution_allowed is False
    assert result.automatic_retry_allowed is False
    assert result.project_sqlite_writes == 0
    assert result.live_shopify_writes == 0


def test_timeout_reaches_fake_sender_after_real_gate_composition():
    result, fake, transport = run()
    assert result.status is ConsolidatedStatus.FAKE_UNKNOWN
    assert result.fake_send_calls == 1
    assert result.journal_events >= 1
    assert result.recovery_state == "ARMED_OUTCOME_UNCERTAIN"
    assert result.shop_identity_queries == 2
    assert result.inventory_queries == 8
    assert fake.identities == 2
    assert fake.read_counts == {"1001": 4, "1002": 4}
    assert transport.calls == 1
    assert_safe(result)


def test_fake_user_errors_are_durable_and_manual_review_only():
    transport = ScriptedFakeShopifyTransport({"data": {"inventorySetQuantities": {
        "userErrors": [{"code": "INVALID_QUANTITY", "field": ["input"], "message": "fake"}],
        "inventoryAdjustmentGroup": None,
    }}})
    result, fake, _ = run(transport=transport)
    assert result.status is ConsolidatedStatus.FAKE_USER_ERRORS
    assert result.fake_send_calls == 1
    assert result.recovery_state == "ARMED_OUTCOME_UNCERTAIN"
    assert_safe(result)


def test_fake_graphql_ack_is_not_inventory_verification():
    # Incorrect reference URI -> classified as unknown, not as evidence.
    transport = ScriptedFakeShopifyTransport({"data": {"inventorySetQuantities": {
        "userErrors": [], "inventoryAdjustmentGroup": {"reason": "correction",
            "referenceDocumentUri": "wrong", "changes": [{"name": "available", "delta": 1,
                                            "quantityAfterChange": 26}]},
    }}})
    result, fake, _ = run(transport=transport)
    assert result.status is ConsolidatedStatus.FAKE_UNKNOWN
    assert_safe(result)


@pytest.mark.parametrize("case", ["wrong_first", "wrong_last"])
def test_shop_mismatch_blocks_before_fake_send(case):
    result, fake, transport = run(fake=FakeShopifyQueryClient(**{case: True}))
    assert result.status is ConsolidatedStatus.PINNED_INSPECTION_BLOCKED
    assert transport.calls == 0
    assert_safe(result)


def test_unapproved_manifest_blocks_before_network():
    result, fake, transport = run(approved=False)
    assert result.status is ConsolidatedStatus.PINNED_INSPECTION_BLOCKED
    assert fake.calls == []
    assert transport.calls == 0
    assert_safe(result)


@pytest.mark.parametrize("drift", [("1001", 0), ("1001", 1), ("1001", 2), ("1001", 3), ("1002", 0), ("1002", 2)])
def test_drift_at_any_stage_blocks_fake_send(drift):
    result, fake, transport = run(fake=FakeShopifyQueryClient(drift=drift))
    assert result.status in {
        ConsolidatedStatus.PINNED_INSPECTION_BLOCKED,
        ConsolidatedStatus.RISK_BLOCKED,
        ConsolidatedStatus.REVIEW_BLOCKED,
    }
    assert transport.calls == 0
    assert_safe(result)


@pytest.mark.parametrize("wrong", [None, "OTHER_SOURCE", "", 7])
def test_untrusted_source_is_rejected_before_network(wrong):
    result, fake, transport = run(proposal_source=wrong)
    assert result.status is ConsolidatedStatus.INPUT_BLOCKED
    assert fake.calls == []
    assert transport.calls == 0
    assert_safe(result)


def test_wrong_pinned_risk_scope_blocks():
    result, fake, transport = run(budget=replace(budget(), location_id="gid://shopify/Location/200"))
    assert result.status is ConsolidatedStatus.INPUT_BLOCKED
    assert fake.calls == []
    assert transport.calls == 0


def test_wrong_pinned_item_blocks_after_prepare():
    wrong = replace(budget(), sku_inventory_items=(
        ("AUTO-1001", "gid://shopify/InventoryItem/9999"),
        ("AUTO-1002", "gid://shopify/InventoryItem/1002"),
    ))
    result, fake, transport = run(budget=wrong)
    assert result.status is ConsolidatedStatus.RISK_BLOCKED
    assert transport.calls == 0


def test_invalid_transport_rejected_before_network():
    plan, manifest, approval = plan_manifest()
    fake = FakeShopifyQueryClient()
    result = rehearse_consolidated_batch(client=fake, expected_shop_id=SHOP_ID,
        location_id=LOC, plan=plan, manifest=manifest, approval_report=approval,
        target_resolver=Resolver(), budget=budget(), proposal_source="CONTROLLED_TEST_SYNTHETIC",
        transport=object())
    assert result.status is ConsolidatedStatus.INPUT_BLOCKED
    assert fake.calls == []


@pytest.mark.parametrize("fail_at", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
def test_network_failure_never_sends_mutation(fail_at):
    result, fake, transport = run(fake=FakeShopifyQueryClient(timeout_at=fail_at))
    assert result.status in {
        ConsolidatedStatus.PINNED_INSPECTION_BLOCKED,
        ConsolidatedStatus.RISK_BLOCKED,
        ConsolidatedStatus.REVIEW_BLOCKED,
    }
    assert transport.calls == 0
    assert_safe(result)


def test_pinned_report_exports_exact_cas_request_from_same_inspection():
    from supplier.batch.live_pinned_readonly_controller import (
        PinnedReadOnlyStatus, inspect_pinned_live_candidate,
    )
    fake = FakeShopifyQueryClient()
    plan, manifest, approval = plan_manifest()
    report = inspect_pinned_live_candidate(
        client=fake, expected_shop_id=SHOP_ID, expected_location_id=LOC,
        plan=plan, manifest=manifest, approval_report=approval,
        target_resolver=Resolver(),
    )
    assert report.status is PinnedReadOnlyStatus.BASELINES_MATCH
    prepared = report.prepared_batch
    assert prepared is not None
    assert prepared.manifest_fingerprint == report.manifest_fingerprint
    assert prepared.plan_fingerprint == report.plan_fingerprint
    assert prepared.preview.variables["idempotencyKey"] == prepared.preview.operation_id
    quantities = prepared.preview.variables["input"]["quantities"]
    assert [(x["changeFromQuantity"], x["quantity"]) for x in quantities] == [(25, 26), (40, 42)]
    assert not report.live_execution_allowed


def test_failed_pinned_review_never_exposes_prepared_request():
    from supplier.batch.live_pinned_readonly_controller import inspect_pinned_live_candidate
    plan, manifest, approval = plan_manifest()
    fake = FakeShopifyQueryClient(wrong_last=True)
    report = inspect_pinned_live_candidate(
        client=fake, expected_shop_id=SHOP_ID, expected_location_id=LOC,
        plan=plan, manifest=manifest, approval_report=approval,
        target_resolver=Resolver(),
    )
    assert report.prepared_batch is None
    assert report.can_continue_to_operator_review is False
