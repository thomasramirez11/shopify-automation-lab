"""A single CLI for a SAVED operation: default read-only; optional one-shot live path.

Shopify is a fake in these tests. No real network connection is created.
"""
from __future__ import annotations

import pytest

from scripts import supplier_batch_live_execute_once as cli
from test_supplier_batch_real_sender_checkpoint import setup


def install_fixture(tmp_path, monkeypatch, *, response="ACK"):
    client, sender, service, kw, archive = setup(tmp_path, result=response)
    policy = kw["budget"]
    monkeypatch.setattr(cli, "DATABASE", tmp_path / "durable_batches.db")
    monkeypatch.setattr(cli, "PINNED_SHOP", kw["expected_shop_id"])
    monkeypatch.setattr(cli, "PINNED_DOMAIN", policy.store_domain)
    monkeypatch.setattr(cli, "PINNED_LOCATION", policy.location_id)
    monkeypatch.setattr(cli, "PINNED_TARGETS", policy.sku_inventory_items)
    monkeypatch.setattr(cli, "build_client", lambda: client)
    monkeypatch.setattr(cli, "connection_factory", lambda: service._recovery._connection_factory)
    return client, service, kw, archive


def args(kw):
    return ["--operation-id", kw["operation_id"]]


def execute_args(kw):
    return args(kw) + [
        "--execute", "--review-fingerprint", kw["expected_review_fingerprint"],
        "--confirm", kw["operator_confirmation"], "--accept-live-risk",
    ]


def test_default_preview_is_read_only(tmp_path, monkeypatch, capsys):
    client, service, kw, _ = install_fixture(tmp_path, monkeypatch)
    monkeypatch.delenv("SUPPLIER_SYNC_LIVE_WRITES", raising=False)
    assert cli.main(args(kw)) == 0
    printed = capsys.readouterr().out
    assert "REVIEW RESULT: READY FOR HUMAN DECISION" in printed
    assert "LIVE SHOPIFY WRITES: 0" in printed
    assert client.real_mutations == 0
    assert service.decision(operation_id=kw["operation_id"]).event_count == 0


def test_without_switch_no_client_no_mutation(tmp_path, monkeypatch):
    client, service, kw, _ = install_fixture(tmp_path, monkeypatch)
    monkeypatch.delenv("SUPPLIER_SYNC_LIVE_WRITES", raising=False)
    assert cli.main(execute_args(kw)) == 2
    assert client.real_mutations == 0
    assert service.decision(operation_id=kw["operation_id"]).event_count == 0


def test_fingerprint_mismatch_fails_before_arming(tmp_path, monkeypatch):
    client, service, kw, _ = install_fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    values = execute_args(kw)
    values[values.index("--review-fingerprint") + 1] = "a" * 64
    assert cli.main(values) == 2
    assert client.real_mutations == 0
    assert service.decision(operation_id=kw["operation_id"]).event_count == 0


def test_invalid_confirmation_fails_before_arming(tmp_path, monkeypatch):
    client, service, kw, _ = install_fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    values = execute_args(kw)
    values[values.index("--confirm") + 1] = "WRONG"
    assert cli.main(values) == 2
    assert client.real_mutations == 0
    assert service.decision(operation_id=kw["operation_id"]).event_count == 0


def test_exact_consent_allows_at_most_one_mutation_then_blocks_replay(tmp_path, monkeypatch):
    client, service, kw, _ = install_fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    assert cli.main(execute_args(kw)) == 0
    assert client.real_mutations == 1
    assert service.decision(operation_id=kw["operation_id"]).automatic_retry_allowed is False
    assert cli.main(execute_args(kw)) == 2
    assert client.real_mutations == 1


def test_timeout_after_apply_remains_uncertain_and_blocks_replay(tmp_path, monkeypatch):
    client, service, kw, _ = install_fixture(tmp_path, monkeypatch, response="TIMEOUT_AFTER_APPLY")
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    assert cli.main(execute_args(kw)) == 0
    assert client.real_mutations == 1
    assert service.decision(operation_id=kw["operation_id"]).automatic_retry_allowed is False
    assert cli.main(execute_args(kw)) == 2
    assert client.real_mutations == 1


def test_preview_after_dispatch_is_blocked(tmp_path, monkeypatch):
    client, _, kw, _ = install_fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("SUPPLIER_SYNC_LIVE_WRITES", "true")
    assert cli.main(execute_args(kw)) == 0
    assert cli.main(args(kw)) == 2
    assert client.real_mutations == 1
