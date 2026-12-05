"""V2.8D/9 local-only, fail-closed CJ test-draft mapping attestation."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import io
import os
import sqlite3
from pathlib import Path
from contextlib import redirect_stdout

import pytest

from scripts.cj_shopify_mapping_attest import main as cli_main
from supplier.mapping.cj_shopify_review import (
    CJShopifyCandidateReport, MappingReviewStatus, V1ShopifyVariant, V1VariantSnapshot,
)
from supplier.mapping.cj_test_attestation import (
    DraftMappingAttestationError, create_draft_test_evidence, fingerprint,
    preview_test_attestation, record_test_attestation, read_test_attestations,
)

SHOP_ID = 'gid://shopify/Shop/102740558196'
DOMAIN = 'cpmczv-rh.myshopify.com'
SKU = 'CJBQ121119301AZ'
VID = '1414489310727639040'
PID = '1414489309330935808'
VARIANT = 'gid://shopify/ProductVariant/57167516926324'
ITEM = 'gid://shopify/InventoryItem/58070026289524'


@pytest.fixture
def snapshot():
    return V1VariantSnapshot(78, '2026-12-02 22:34:22',
        (V1ShopifyVariant(VARIANT, SKU, 'one size', ITEM, '2026-12-02 22:34:22'),))


@pytest.fixture
def report():
    return CJShopifyCandidateReport(
        status=MappingReviewStatus.DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW,
        cj_pid=PID, cj_vid=VID, cj_sku=SKU, cj_name="Men's Military Cap Cyan One size",
        shopify_variant_id=VARIANT, shopify_sku=SKU,
        shopify_title='one size', shopify_product_title='LAB TEST-CJ Military Cap Cyan (NOT FOR SALE)',
        sku_exact=True, v1_sync_run=78, shop_id=SHOP_ID, shopify_product_status='DRAFT',
    )


@pytest.fixture
def evidence(report, snapshot):
    return create_draft_test_evidence(report=report, snapshot=snapshot, shop_domain=DOMAIN)


def test_01_evidence_is_immutable_non_authoritative(evidence):
    assert evidence.kind == 'OPERATOR_ATTESTED_TEST_DRAFT_ONLY'
    assert evidence.shopify_inventory_item_id == ITEM
    assert evidence.active_for_supplier_sync is False
    assert evidence.inventory_authority == 'UNVERIFIED'
    assert evidence.shopify_write_authorized is False


def test_02_stable_fingerprint(evidence):
    assert fingerprint(evidence) == fingerprint(evidence)
    assert len(fingerprint(evidence)) == 64


def test_03_readonly_preview_does_not_create_db(tmp_path, evidence):
    db_path = tmp_path / 'data' / 'attest.db'
    assert preview_test_attestation(evidence=evidence, db_path=db_path) == ('NEW', fingerprint(evidence))
    assert not db_path.exists()
    assert not db_path.parent.exists()


def test_04_record_creates_one_local_evidence(tmp_path, evidence):
    path = tmp_path / 'attest.db'
    assert record_test_attestation(
        evidence=evidence, db_path=path, approved_sha256=fingerprint(evidence),
        operator_asserted_same_test_product=True,
    ) == 'NEW'
    records = read_test_attestations(path)
    assert len(records) == 1
    assert records[0].evidence == evidence
    assert records[0].evidence_sha256 == fingerprint(evidence)


def test_05_idempotent_rerun_even_if_new_v1_run(tmp_path, evidence):
    path = tmp_path / 'attest.db'
    kwargs = dict(db_path=path, approved_sha256=fingerprint(evidence),
                  operator_asserted_same_test_product=True, evidence=evidence)
    assert record_test_attestation(**kwargs) == 'NEW'
    before = len(read_test_attestations(path))
    assert record_test_attestation(**kwargs) == 'ALREADY_RECORDED'
    updated = replace(evidence, v1_sync_run=79, v1_sync_completed_at='2026-12-03')
    assert record_test_attestation(evidence=updated, db_path=path,
        approved_sha256=fingerprint(updated), operator_asserted_same_test_product=True) == 'ALREADY_RECORDED'
    assert len(read_test_attestations(path)) == before


@pytest.mark.parametrize('field,changed', [
    ('cj_vid', '1414489310727639999'),
    ('cj_pid', '1414489309330935899'),
    ('cj_sku', 'CJBQ121119301XX'),
    ('shopify_inventory_item_id', 'gid://shopify/InventoryItem/58070026289525'),
    ('shopify_variant_id', 'gid://shopify/ProductVariant/57167516926325'),
])
def test_06_registry_conflicting_identifiers_fail_closed(tmp_path, evidence, field, changed):
    path = tmp_path / 'attest.db'
    record_test_attestation(evidence=evidence, db_path=path,
        approved_sha256=fingerprint(evidence), operator_asserted_same_test_product=True)
    new = replace(evidence, **{field: changed})
    with pytest.raises(DraftMappingAttestationError, match='conflicts'):
        record_test_attestation(evidence=new, db_path=path,
            approved_sha256=fingerprint(new), operator_asserted_same_test_product=True)
    assert len(read_test_attestations(path)) == 1


@pytest.mark.parametrize('approval,asserted', [
    ('bad', True), ('0'*64, True), (None, True), ('f'*64, False),
])
def test_07_missing_wrong_fingerprint_or_assertion_denied(tmp_path, evidence, approval, asserted):
    path = tmp_path / 'attest.db'
    with pytest.raises(DraftMappingAttestationError):
        record_test_attestation(evidence=evidence, db_path=path,
            approved_sha256=approval, operator_asserted_same_test_product=asserted)
    assert not path.exists()


def test_08_explicit_operator_assertion_is_required_even_with_valid_hash(tmp_path, evidence):
    with pytest.raises(DraftMappingAttestationError, match='assertion'):
        record_test_attestation(evidence=evidence, db_path=tmp_path / 'a.db',
            approved_sha256=fingerprint(evidence), operator_asserted_same_test_product=False)


def test_09_registry_tampering_detected_on_read(tmp_path, evidence):
    path = tmp_path / 'attest.db'
    record_test_attestation(evidence=evidence, db_path=path,
        approved_sha256=fingerprint(evidence), operator_asserted_same_test_product=True)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE cj_test_mapping_attestations SET evidence_json='{}'")
    with pytest.raises(DraftMappingAttestationError, match='integrity'):
        read_test_attestations(path)


def test_10_tampering_prevents_all_new_writes(tmp_path, evidence):
    path = tmp_path / 'attest.db'
    record_test_attestation(evidence=evidence, db_path=path,
        approved_sha256=fingerprint(evidence), operator_asserted_same_test_product=True)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE cj_test_mapping_attestations SET evidence_sha256=?", ('0'*64,))
    with pytest.raises(DraftMappingAttestationError, match='integrity'):
        record_test_attestation(evidence=replace(evidence, shop_id='gid://shopify/Shop/124'),
            db_path=path, approved_sha256=fingerprint(replace(evidence, shop_id='gid://shopify/Shop/124')),
            operator_asserted_same_test_product=True)
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT COUNT(*) FROM cj_test_mapping_attestations').fetchone()[0] == 1


@pytest.mark.parametrize('new_status', [
    MappingReviewStatus.NO_EXACT_SKU_MATCH,
    MappingReviewStatus.HUMAN_PRODUCT_IDENTITY_REVIEW,
    MappingReviewStatus.AMBIGUOUS_SHOPIFY_SKU,
    MappingReviewStatus.EXISTING_MAPPING_CONFLICT,
])
def test_11_only_exact_zero_draft_review_qualifies(report, snapshot, new_status):
    with pytest.raises(DraftMappingAttestationError):
        create_draft_test_evidence(report=replace(report, status=new_status),
            snapshot=snapshot, shop_domain=DOMAIN)


@pytest.mark.parametrize('mod', [
    {'mapping_verified':True}, {'inventory_ownership_verified':True},
    {'shopify_write_authorized':True}, {'shopify_target_quantity':0},
    {'sku_exact':False}, {'shopify_sku':'WRONG'},
    {'shopify_product_status':'ACTIVE'}, {'v1_sync_run':77},
])
def test_12_any_unsafe_report_field_blocks(report, snapshot, mod):
    with pytest.raises(DraftMappingAttestationError):
        create_draft_test_evidence(report=replace(report, **mod),
            snapshot=snapshot, shop_domain=DOMAIN)


def test_13_variant_missing_from_v1_fails_closed(report, snapshot):
    with pytest.raises(DraftMappingAttestationError, match='V1'):
        create_draft_test_evidence(report=report, snapshot=replace(snapshot, variants=()),
            shop_domain=DOMAIN)


def test_14_invalid_store_domain_fails_closed(report, snapshot):
    with pytest.raises(DraftMappingAttestationError, match='identifiers'):
        create_draft_test_evidence(report=report, snapshot=snapshot,
            shop_domain='untrusted.example.com')


def test_15_symlink_is_refused(tmp_path, evidence, monkeypatch):
    """Reject a real symlink, or simulate only when Windows denies its creation.

    Windows normally needs Developer Mode or a special privilege to create
    symbolic links. That setup limitation must not prevent us from testing
    the application's explicit `Path.is_symlink()` safety guard.
    """
    target = tmp_path / 'target.db'
    target.write_bytes(b'do not overwrite')
    link = tmp_path / 'link.db'
    try:
        link.symlink_to(target)
    except OSError as exc:
        # WinError 1314 means the test process lacks symlink-creation privilege.
        # Do not hide unrelated OS errors (including other Windows failures).
        if os.name != 'nt' or getattr(exc, 'winerror', None) != 1314:
            raise

        original_is_symlink = Path.is_symlink

        def is_symlink_with_test_link(path):
            # The actual link cannot be created on this Windows machine.
            # Simulate only this path; preserve normal behavior elsewhere.
            return path == link or original_is_symlink(path)

        monkeypatch.setattr(Path, 'is_symlink', is_symlink_with_test_link)

    with pytest.raises(DraftMappingAttestationError, match='symlink'):
        record_test_attestation(evidence=evidence, db_path=link,
            approved_sha256=fingerprint(evidence), operator_asserted_same_test_product=True)
    assert target.read_bytes() == b'do not overwrite'
    assert not link.exists() or link.is_symlink()


def test_16_local_readonly_preview_after_record(tmp_path, evidence):
    path = tmp_path / 'attest.db'
    record_test_attestation(evidence=evidence, db_path=path,
        approved_sha256=fingerprint(evidence), operator_asserted_same_test_product=True)
    assert preview_test_attestation(evidence=evidence, db_path=path)[0] == 'ALREADY_RECORDED'


def test_17_registry_cli_inspect_does_not_create_db(tmp_path, monkeypatch):
    monkeypatch.setattr('scripts.cj_shopify_mapping_attest.REGISTRY', tmp_path / 'empty.db')
    out = io.StringIO()
    with redirect_stdout(out):
        result = cli_main(['--inspect'])
    assert result == 0
    assert 'TEST MAPPINGS: 0' in out.getvalue()
    assert not (tmp_path / 'empty.db').exists()


def test_18_cli_requires_explicit_record_confirmation():
    out = io.StringIO()
    with redirect_stdout(out):
        result = cli_main(['--record','--pid',PID,'--vid',VID,'--shopify-variant-id',VARIANT])
    assert result == 2
    assert '--record requires' in out.getvalue()


def test_19_cli_refuses_approval_in_readonly_preview():
    out = io.StringIO()
    with redirect_stdout(out):
        result = cli_main(['--read','--pid',PID,'--vid',VID,'--shopify-variant-id',VARIANT,
            '--acknowledge-test-product'])
    assert result == 2
    assert 'approvals only apply' in out.getvalue()


def test_20_cli_rejects_bad_variant_gid_before_network():
    out = io.StringIO()
    with redirect_stdout(out):
        result = cli_main(['--read','--pid',PID,'--vid',VID,'--shopify-variant-id','not-an-id'])
    assert result == 2
    assert 'exact CJ PID' in out.getvalue()


def test_21_cli_does_not_support_execute_flags():
    import argparse
    with pytest.raises(SystemExit) as exc:
        cli_main(['--execute'])
    assert exc.value.code == 2


def test_22_corrupted_sqlite_schema_fails_closed(tmp_path, evidence):
    path = tmp_path / 'attest.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE unrelated(x TEXT)')
    with pytest.raises(DraftMappingAttestationError, match='schema'):
        preview_test_attestation(evidence=evidence, db_path=path)


def test_23_no_shopify_or_cj_data_is_stored_in_logs(tmp_path, evidence):
    path = tmp_path / 'attest.db'
    record_test_attestation(evidence=evidence, db_path=path,
        approved_sha256=fingerprint(evidence), operator_asserted_same_test_product=True)
    assert 'api_key' not in path.read_bytes().decode('latin1').lower()
    assert 'access_token' not in path.read_bytes().decode('latin1').lower()


def test_24_duplicate_v1_sku_is_never_attestable(report, snapshot):
    duplicate = V1ShopifyVariant('gid://shopify/ProductVariant/999999', SKU,
        'duplicate', 'gid://shopify/InventoryItem/888888', '2026-12-02')
    with pytest.raises(DraftMappingAttestationError, match='ambiguous'):
        create_draft_test_evidence(report=report, snapshot=replace(snapshot,
            variants=snapshot.variants + (duplicate,)), shop_domain=DOMAIN)
