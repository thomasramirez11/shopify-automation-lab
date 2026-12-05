"""V2.8B/13: test *real* send path using a fully local fake ShopifyClient.

These are not live HTTP tests. We verify the production method does one
GraphQL mutation ONLY after durable arming, then blocks all further attempts.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager

import pytest

from supplier.batch.live_controlled_batch_sender import (
    ControlledRealBatchSender, LiveAttemptStatus, make_local_confirmation,
)
from supplier.batch.live_intent_repository import SupplierLiveBatchIntentRepository
from supplier.batch.live_pinned_readonly_controller import inspect_pinned_live_candidate
from supplier.batch.live_readonly_archive import ReadOnlyRecoveryArchive
from supplier.batch.live_readonly_query_fence import ReadOnlyShopifyQueryFence
from supplier.batch.live_real_receipt_repository import SupplierLiveBatchRealReceiptRepository
from supplier.batch.live_recovery_repository import SupplierLiveBatchRecoveryRepository
from supplier.batch.live_recovery_service import SupplierLiveBatchRecoveryService
from supplier.batch.live_risk_budget import assess_test_operation, RiskStatus
from supplier.batch.live_request_contract import INVENTORY_SET_QUANTITIES
from supplier.batch.live_response_policy import SimulatedResponseStatus
from supplier.batch.live_store_identity import SHOP_IDENTITY_QUERY
from supplier.execution.readback import ShopifyInventoryReadbackAdapter, INVENTORY_READBACK_QUERY
from test_supplier_batch_consolidated_rehearsal_checkpoint import (
    FakeShopifyQueryClient, LOC, SHOP_ID, budget, plan_manifest, Resolver,
)


class LocalMutationClient(FakeShopifyQueryClient):
    """Responds to Shopify GraphQL in memory; never makes an HTTP request."""
    def __init__(self, *, result="ACK", drift=None, wrong_first=False, wrong_last=False):
        super().__init__(drift=drift, wrong_first=wrong_first, wrong_last=wrong_last)
        self.response = result
        self.real_mutations = 0
        self.levels = {"1001": 25, "1002": 40}

    def graphql(self, query, variables):
        if query == INVENTORY_SET_QUANTITIES:
            self.real_mutations += 1
            assert len(variables["input"]["quantities"]) == 2
            for q in variables["input"]["quantities"]:
                suffix = q["inventoryItemId"].rsplit("/", 1)[-1]
                assert q["changeFromQuantity"] == self.levels[suffix]
            if self.response in ("ACK", "TIMEOUT_AFTER_APPLY", "UNKNOWN"):
                for q in variables["input"]["quantities"]:
                    suffix = q["inventoryItemId"].rsplit("/", 1)[-1]
                    self.levels[suffix] = q["quantity"]
            if self.response == "TIMEOUT_AFTER_APPLY":
                raise TimeoutError("simulated lost response after applying write")
            if self.response == "ERRORS":
                return {"inventorySetQuantities": {
                    "userErrors": [{"code": "INVALID_QUANTITY", "message": "synthetic rejection"}],
                    "inventoryAdjustmentGroup": None,
                }}
            if self.response == "UNKNOWN":
                return {"unexpected": None}
            return {"inventorySetQuantities": {
                "userErrors": [],
                "inventoryAdjustmentGroup": {
                    "reason": "correction",
                    "referenceDocumentUri": variables["input"]["referenceDocumentUri"],
                    "changes": [{"name": "available", "delta": 1,
                                 "quantityAfterChange": None}],
                },
            }}
        result = super().graphql(query, variables)
        if query == INVENTORY_READBACK_QUERY:
            suffix = variables["inventoryItemId"].rsplit("/", 1)[-1]
            if result["inventoryItem"]["inventoryLevel"] is not None:
                result["inventoryItem"]["inventoryLevel"]["quantities"][0]["quantity"] = self.levels[suffix]
        return result


def setup(tmp_path, *, result="ACK", wrong_first=False):
    client = LocalMutationClient(result=result, wrong_first=wrong_first)
    plan, manifest, approval = plan_manifest()
    pinned = inspect_pinned_live_candidate(
        client=client, expected_shop_id=SHOP_ID, expected_location_id=LOC,
        plan=plan, manifest=manifest, approval_report=approval,
        target_resolver=Resolver(),
    )
    assert pinned.prepared_batch is not None
    op = pinned.prepared_batch.preview.operation_id
    filename = tmp_path / "durable_batches.db"

    @contextmanager
    def factory():
        db = sqlite3.connect(filename, timeout=10)
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    service = SupplierLiveBatchRecoveryService(
        intent_repository=SupplierLiveBatchIntentRepository(connection_factory=factory),
        recovery_repository=SupplierLiveBatchRecoveryRepository(connection_factory=factory),
    )
    service.prepare(pinned.prepared_batch)
    archive = ReadOnlyRecoveryArchive(filename)
    policy = budget()
    risk = assess_test_operation(
        archive=archive, operation_id=op,
        expected_plan_fingerprint=pinned.prepared_batch.plan_fingerprint,
        expected_manifest_fingerprint=pinned.prepared_batch.manifest_fingerprint,
        observed_store_domain=policy.store_domain,
        proposal_source="CONTROLLED_TEST_SYNTHETIC", budget=policy,
        readback_port=ShopifyInventoryReadbackAdapter(ReadOnlyShopifyQueryFence(client)),
    )
    assert risk.status is RiskStatus.REVIEW_OK_FOR_FURTHER_DESIGN
    sender = ControlledRealBatchSender(
        client=client, archive=archive, recovery_service=service,
        real_receipts=SupplierLiveBatchRealReceiptRepository(connection_factory=factory),
    )
    kw = dict(
        operation_id=op, expected_shop_id=SHOP_ID,
        expected_plan_fingerprint=pinned.prepared_batch.plan_fingerprint,
        expected_manifest_fingerprint=pinned.prepared_batch.manifest_fingerprint,
        expected_review_fingerprint=risk.reviewed_fingerprint, budget=policy,
        operator_confirmation=make_local_confirmation(
            operation_id=op, review_fingerprint=risk.reviewed_fingerprint, budget=policy,
        ),
        live_writes_enabled=True,
    )
    return client, sender, service, kw, archive


def test_live_sender_blocks_without_environment_switch(tmp_path, monkeypatch):
    client, sender, service, kw, _ = setup(tmp_path)
    monkeypatch.delenv("SUPPLIER_SYNC_LIVE_WRITES", raising=False)
    attempt = sender.send_once(**kw)
    assert attempt.status is LiveAttemptStatus.BLOCKED
    assert client.real_mutations == 0 and not service._recovery.events(kw["operation_id"])


def test_live_sender_blocks_without_explicit_enable(tmp_path, monkeypatch):
    client, sender, service, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**{**kw, "live_writes_enabled": False})
    assert attempt.status is LiveAttemptStatus.BLOCKED and client.real_mutations == 0


def test_wrong_operator_phrase_never_arms_or_sends(tmp_path, monkeypatch):
    client, sender, service, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**{**kw, "operator_confirmation": "WRONG"})
    assert attempt.status is LiveAttemptStatus.BLOCKED
    assert client.real_mutations == 0 and service.decision(operation_id=kw["operation_id"]).event_count == 0


def test_success_is_one_request_with_durable_receipt_and_readback(tmp_path, monkeypatch):
    client, sender, service, kw, archive = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**kw)
    assert attempt.status is LiveAttemptStatus.ACKNOWLEDGED_NEEDS_RECONCILIATION
    assert attempt.network_mutation_attempts == 1
    assert attempt.inventory_verified_by_mutation_response is False
    assert client.real_mutations == 1
    assert client.levels == {"1001": 26, "1002": 42}
    assert attempt.recovery_state == "READBACK_TARGET_OBSERVED"
    assert service.decision(operation_id=kw["operation_id"]).automatic_retry_allowed is False
    assert archive.load_verified(kw["operation_id"])[1]
    with sqlite3.connect(tmp_path / "durable_batches.db") as db:
        assert db.execute("SELECT count(*) FROM supplier_live_batch_real_receipts").fetchone()[0] == 1
    second = sender.send_once(**kw)
    assert second.status is LiveAttemptStatus.BLOCKED and client.real_mutations == 1


@pytest.mark.parametrize("response, status", [
    ("ERRORS", LiveAttemptStatus.USER_ERRORS_REQUIRE_RECONCILIATION),
    ("TIMEOUT_AFTER_APPLY", LiveAttemptStatus.UNKNOWN_REQUIRES_RECONCILIATION),
    ("UNKNOWN", LiveAttemptStatus.UNKNOWN_REQUIRES_RECONCILIATION),
])
def test_non_success_cases_never_auto_retry(tmp_path, monkeypatch, response, status):
    client, sender, service, kw, _ = setup(tmp_path, result=response)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**kw)
    assert attempt.status is status and client.real_mutations == 1
    assert attempt.automatic_retry_allowed is False
    assert sender.send_once(**kw).status is LiveAttemptStatus.BLOCKED
    assert client.real_mutations == 1
    assert service.decision(operation_id=kw["operation_id"]).automatic_retry_allowed is False


def test_wrong_pinned_shop_never_mutates(tmp_path, monkeypatch):
    client, sender, _, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**{**kw, "expected_shop_id": "gid://shopify/Shop/99999"})
    assert attempt.status is LiveAttemptStatus.BLOCKED and client.real_mutations == 0


def test_review_fingerprint_change_never_mutates(tmp_path, monkeypatch):
    client, sender, _, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**{**kw, "expected_review_fingerprint": "a" * 64})
    assert attempt.status is LiveAttemptStatus.BLOCKED and client.real_mutations == 0


def test_source_authority_policy_blocks_not_attested_supplier(tmp_path, monkeypatch):
    client, sender, _, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**{**kw, "proposal_source": "UNVERIFIED_SUPPLIER_FEED"})
    assert attempt.status is LiveAttemptStatus.BLOCKED and client.real_mutations == 0


def test_malformed_stored_receipt_cannot_be_modified(tmp_path, monkeypatch):
    client, sender, _, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**kw)
    assert attempt.network_mutation_attempts == 1
    with sqlite3.connect(tmp_path / "durable_batches.db") as db:
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("UPDATE supplier_live_batch_real_receipts SET reason_code='TAMPERED'")


def test_persistent_recovery_after_recreating_sender(tmp_path, monkeypatch):
    client, sender, service, kw, archive = setup(tmp_path, result="TIMEOUT_AFTER_APPLY")
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**kw)
    assert attempt.network_mutation_attempts == 1
    restarted = ControlledRealBatchSender(
        client=client, archive=archive, recovery_service=service,
        real_receipts=sender._receipts,
    )
    blocked = restarted.send_once(**kw)
    assert blocked.status is LiveAttemptStatus.BLOCKED
    assert client.real_mutations == 1


def test_reused_consent_phrase_under_different_risk_budget_is_invalid(tmp_path, monkeypatch):
    from dataclasses import replace
    client, sender, _, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    modified = replace(kw["budget"], max_target_quantity=101)
    assert make_local_confirmation(
        operation_id=kw["operation_id"],
        review_fingerprint=kw["expected_review_fingerprint"],
        budget=modified,
    ) != kw["operator_confirmation"]
    attempt = sender.send_once(**{**kw, "budget": modified})
    assert attempt.status is LiveAttemptStatus.BLOCKED and client.real_mutations == 0


def test_wrong_location_risk_scope_blocks(tmp_path, monkeypatch):
    from dataclasses import replace
    client, sender, _, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    policy = replace(kw["budget"], location_id="gid://shopify/Location/555")
    attempt = sender.send_once(**{
        **kw, "budget": policy,
        "operator_confirmation": make_local_confirmation(
            operation_id=kw["operation_id"],
            review_fingerprint=kw["expected_review_fingerprint"], budget=policy,
        ),
    })
    assert attempt.status is LiveAttemptStatus.BLOCKED
    assert client.real_mutations == 0


def test_invalid_proposal_source_fails_before_reading_store(tmp_path, monkeypatch):
    client, sender, _, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    count = len(client.calls)
    attempt = sender.send_once(**{**kw, "proposal_source": "UNVERIFIED_FEED"})
    assert attempt.status is LiveAttemptStatus.BLOCKED
    assert len(client.calls) == count and client.real_mutations == 0


def test_stale_inventory_blocks_before_durable_arm(tmp_path, monkeypatch):
    client, sender, service, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    client.levels["1001"] = 24
    attempt = sender.send_once(**kw)
    assert attempt.status is LiveAttemptStatus.BLOCKED
    assert client.real_mutations == 0
    assert service.decision(operation_id=kw["operation_id"]).event_count == 0


def test_durable_arm_failure_never_mutates(tmp_path, monkeypatch):
    client, sender, service, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    def denied_arm(**kwargs):
        raise RuntimeError("synthetic db unavailable")
    monkeypatch.setattr(service, "arm_dispatch", denied_arm)
    attempt = sender.send_once(**kw)
    assert attempt.status is LiveAttemptStatus.BLOCKED
    assert client.real_mutations == 0


def test_invalid_graphql_response_requires_manual_reconciliation(tmp_path, monkeypatch):
    client, sender, service, kw, _ = setup(tmp_path, result="UNKNOWN")
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    attempt = sender.send_once(**kw)
    assert attempt.status is LiveAttemptStatus.UNKNOWN_REQUIRES_RECONCILIATION
    assert attempt.inventory_verified_by_mutation_response is False
    assert service.decision(operation_id=kw["operation_id"]).automatic_retry_allowed is False
    assert client.real_mutations == 1


def test_real_receipt_cannot_be_deleted(tmp_path, monkeypatch):
    client, sender, service, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    assert sender.send_once(**kw).network_mutation_attempts == 1
    with sqlite3.connect(tmp_path / "durable_batches.db") as db:
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("DELETE FROM supplier_live_batch_real_receipts")


def test_local_operator_confirmation_never_authenticates_operator(tmp_path, monkeypatch):
    client, sender, service, kw, _ = setup(tmp_path)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    out = sender.send_once(**kw)
    assert out.requires_human_review is True
    assert out.automatic_retry_allowed is False
    assert out.inventory_verified_by_mutation_response is False
    assert client.real_mutations == 1
