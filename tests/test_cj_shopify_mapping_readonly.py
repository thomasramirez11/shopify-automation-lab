"""V2.8D/7: zero-network tests of read-only CJ↔Shopify mapping review."""
from __future__ import annotations

import io
import sqlite3
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from supplier.adapters.cj_catalog import CJVariant
from supplier.mapping.cj_shopify_review import (
    CJShopifyReviewError, MappingReviewStatus, V1ShopifyVariant,
    SHOPIFY_VARIANT_REVIEW_QUERY, read_v1_variant_snapshot,
    review_cj_shopify_candidate,
)
from supplier.mapping.models import SupplierVariantMapping
from scripts.cj_shopify_mapping_readonly import main

PID = "1414489309330935808"
VID = "1414489310727639040"
SKU = "CJBQ121119301AZ"
SHOP_ID = "gid://shopify/Shop/102740558196"
DOMAIN = "cpmczv-rh.myshopify.com"
VARIANT_ID = "gid://shopify/ProductVariant/56166258147700"
ITEM_ID = "gid://shopify/InventoryItem/57048990908788"


def database(path: Path, *, sku: str = SKU, inventory_item: str | None = ITEM_ID,
             run_status: str = "success", duplicate: bool = False) -> Path:
    with sqlite3.connect(path) as db:
        db.executescript("""
        CREATE TABLE sync_runs(id INTEGER PRIMARY KEY,status TEXT,completed_at TEXT);
        CREATE TABLE variants(shopify_variant_id TEXT PRIMARY KEY,sku TEXT,title TEXT,
            inventory_item_id TEXT,synced_at TEXT);
        """)
        db.execute("INSERT INTO sync_runs VALUES(77,?,?)", (run_status, "2026-11-26 15:56:33"))
        db.execute("INSERT INTO variants VALUES(?,?,?,?,?)", (
            VARIANT_ID, sku, "Test cap", inventory_item, "2026-11-26 15:56:33"))
        if duplicate:
            db.execute("INSERT INTO variants VALUES(?,?,?,?,?)", (
                "gid://shopify/ProductVariant/987654", sku, "Other cap",
                "gid://shopify/InventoryItem/987654", "2026-11-26 15:56:33"))
    return path


class FakeCJ:
    def __init__(self, rows=None):
        self.rows = (CJVariant(PID, VID, SKU, "Men's Military Cap Cyan One size"),) if rows is None else rows
        self.calls = []

    def variants(self, pid):
        self.calls.append(pid)
        return self.rows


class FakeShopify:
    store_domain = DOMAIN
    def __init__(self, *, shop_id=SHOP_ID, sku=SKU, variant_id=VARIANT_ID,
                 item_id=ITEM_ID, tracked=True, status="ACTIVE", product_title="Test cap"):
        self.shop_id = shop_id
        self.sku = sku
        self.variant_id = variant_id
        self.item_id = item_id
        self.tracked = tracked
        self.status = status
        self.product_title = product_title
        self.calls = []

    def graphql(self, query, variables=None):
        assert "mutation" not in query.lower()
        self.calls.append((query, variables))
        if "ShopifyAutomationLabStoreIdentity" in query:
            return {"shop": {"id": self.shop_id, "myshopifyDomain": DOMAIN}}
        if query == SHOPIFY_VARIANT_REVIEW_QUERY:
            assert variables == {"id": VARIANT_ID}
            return {"productVariant": {
                "id": self.variant_id, "sku": self.sku, "title": "Cyan One size",
                "product": {"id": "gid://shopify/Product/100", "title": self.product_title,
                            "status": self.status},
                "inventoryItem": {"id": self.item_id, "tracked": self.tracked},
            }}
        raise AssertionError("Unknown Shopify query")


def inspect(path, *, cj=None, shopify=None, shopify_variant_id=None, mapping=()):
    return review_cj_shopify_candidate(
        catalog=cj or FakeCJ(), client=shopify or FakeShopify(),
        snapshot=read_v1_variant_snapshot(path), cj_pid=PID, cj_vid=VID,
        expected_shop_id=SHOP_ID, expected_domain=DOMAIN,
        shopify_variant_id=shopify_variant_id, active_mappings=mapping,
    )


def test_01_existing_v1_database_is_only_read(tmp_path):
    path = database(tmp_path / "v1.db")
    original = path.read_bytes()
    report = read_v1_variant_snapshot(path)
    assert report.sync_run == 77
    assert len(report.variants) == 1
    assert report.variants[0].inventory_item_id == ITEM_ID
    assert path.read_bytes() == original


def test_02_missing_db_fails_without_creating(tmp_path):
    path = tmp_path / "absent.db"
    with pytest.raises(CJShopifyReviewError, match="not found"):
        read_v1_variant_snapshot(path)
    assert not path.exists()


def test_03_no_successful_v1_sync_fails(tmp_path):
    with pytest.raises(CJShopifyReviewError, match="successful"):
        read_v1_variant_snapshot(database(tmp_path / "v1.db", run_status="failed"))


def test_04_invalid_inventory_item_id_fails(tmp_path):
    with pytest.raises(CJShopifyReviewError, match="inventory item"):
        read_v1_variant_snapshot(database(tmp_path / "v1.db", inventory_item="bad"))


def test_05_local_variant_review_bound(tmp_path):
    with pytest.raises(CJShopifyReviewError, match="review limit"):
        read_v1_variant_snapshot(database(tmp_path / "v1.db"), max_variants=0)


def test_06_identical_sku_returns_review_only(tmp_path):
    path = database(tmp_path / "v1.db")
    shopify = FakeShopify()
    report = inspect(path, shopify=shopify)
    assert report.status == MappingReviewStatus.HUMAN_PRODUCT_IDENTITY_REVIEW
    assert report.sku_exact is True
    assert report.shopify_variant_id == VARIANT_ID
    assert len(shopify.calls) == 2
    assert all("mutation" not in query.lower() for query, _ in shopify.calls)
    assert not report.mapping_verified
    assert not report.shopify_write_authorized
    assert report.shopify_target_quantity is None


def test_07_no_exact_sku_requires_new_legitimate_shopify_variant(tmp_path):
    path = database(tmp_path / "v1.db", sku="AUTO-Cap-001")
    shopify = FakeShopify()
    report = inspect(path, shopify=shopify)
    assert report.status == MappingReviewStatus.NO_EXACT_SKU_MATCH
    assert report.shopify_variant_id is None
    assert len(shopify.calls) == 1  # store identity only


def test_08_explicit_id_with_different_sku_still_review_only(tmp_path):
    path = database(tmp_path / "v1.db", sku="BRANDED-CAP")
    r = inspect(path, shopify=FakeShopify(sku="BRANDED-CAP"), shopify_variant_id=VARIANT_ID)
    assert r.status == MappingReviewStatus.HUMAN_PRODUCT_IDENTITY_REVIEW
    assert r.sku_exact is False
    assert not r.mapping_verified


def test_09_duplicate_exact_sku_is_ambiguous(tmp_path):
    path = database(tmp_path / "v1.db", duplicate=True)
    r = inspect(path)
    assert r.status == MappingReviewStatus.AMBIGUOUS_SHOPIFY_SKU
    assert r.shopify_variant_id is None


def test_10_existing_mapping_on_variant_blocks(tmp_path):
    path = database(tmp_path / "v1.db")
    old = SupplierVariantMapping("demo_supplier", "AUTO-CAP-001", VARIANT_ID, SKU)
    r = inspect(path, mapping=(old,))
    assert r.status == MappingReviewStatus.EXISTING_MAPPING_CONFLICT
    assert not r.mapping_verified


def test_11_existing_cj_sku_mapping_elsewhere_blocks(tmp_path):
    path = database(tmp_path / "v1.db")
    old = SupplierVariantMapping("cj", SKU, "gid://shopify/ProductVariant/123456", "OTHER")
    r = inspect(path, mapping=(old,))
    assert r.status == MappingReviewStatus.EXISTING_MAPPING_CONFLICT


@pytest.mark.parametrize("bad", ["", "BAD VID", "123", None, True, "X" * 201])
def test_12_bad_cj_vid_fails_before_any_network(tmp_path, bad):
    cj, shop = FakeCJ(), FakeShopify()
    with pytest.raises(CJShopifyReviewError, match="invalid"):
        review_cj_shopify_candidate(
            catalog=cj, client=shop, snapshot=read_v1_variant_snapshot(database(tmp_path / "v1.db")),
            cj_pid=PID, cj_vid=bad, expected_shop_id=SHOP_ID, expected_domain=DOMAIN)
    assert shop.calls == []
    assert cj.calls == []


def test_13_wrong_shop_id_fails_before_cj_access(tmp_path):
    cj = FakeCJ()
    with pytest.raises(CJShopifyReviewError, match="pinned"):
        inspect(database(tmp_path / "v1.db"), cj=cj, shopify=FakeShopify(shop_id="gid://shopify/Shop/999999"))
    assert cj.calls == []


def test_14_wrong_shop_domain_fails_before_cj_access(tmp_path):
    cj = FakeCJ()
    shopify = FakeShopify()
    shopify.store_domain = "other.myshopify.com"
    with pytest.raises(CJShopifyReviewError, match="identity"):
        inspect(database(tmp_path / "v1.db"), cj=cj, shopify=shopify)
    assert cj.calls == []


def test_15_pid_vid_not_linked(tmp_path):
    cj = FakeCJ(rows=(CJVariant(PID, "00009999999999", SKU, "Other"),))
    with pytest.raises(CJShopifyReviewError, match="relationship"):
        inspect(database(tmp_path / "v1.db"), cj=cj)


def test_16_missing_explicit_variant_in_v1(tmp_path):
    with pytest.raises(CJShopifyReviewError, match="absent"):
        inspect(database(tmp_path / "v1.db"), shopify_variant_id="gid://shopify/ProductVariant/999999")


@pytest.mark.parametrize("broken", [
    {"variant_id": "gid://shopify/ProductVariant/123456"},
    {"sku": "DIFFERENT"},
    {"item_id": "gid://shopify/InventoryItem/987654"},
    {"tracked": False},
    {"status": "DRAFT"},
    {"product_title": "\x1b[31mInjected"},
])
def test_17_untrusted_or_drifted_live_shopify_is_blocked(tmp_path, broken):
    with pytest.raises(CJShopifyReviewError):
        inspect(database(tmp_path / "v1.db"), shopify=FakeShopify(**broken))


def test_18_missing_v1_inventory_item_is_blocked(tmp_path):
    with pytest.raises(CJShopifyReviewError, match="inventory item"):
        inspect(database(tmp_path / "v1.db", inventory_item=None))


def test_19_explicit_invalid_shopify_gid_rejected(tmp_path):
    with pytest.raises(CJShopifyReviewError, match="variant ID"):
        inspect(database(tmp_path / "v1.db"), shopify_variant_id="not-a-gid")


def test_20_list_cli_no_network_or_sqlite_writes(tmp_path):
    path = database(tmp_path / "v1.db")
    output = io.StringIO()
    from config import settings
    with patch.object(settings, "DATABASE_PATH", path):
        with patch("scripts.cj_shopify_mapping_readonly.CJAuthClient") as cj:
            with redirect_stdout(output):
                assert main(["--list-shopify"]) == 0
            cj.assert_not_called()
    assert "V1_SHOPIFY_VARIANTS_READ_ONLY" in output.getvalue()
    assert "CJ/SHOPIFY NETWORK: 0" in output.getvalue()


def test_21_no_read_flag_is_nop(tmp_path):
    out = io.StringIO()
    with patch("scripts.cj_shopify_mapping_readonly.CJAuthClient") as cj:
        with redirect_stdout(out):
            assert main(["--pid", PID, "--vid", VID]) == 0
        cj.assert_not_called()
    assert "NOT RUN" in out.getvalue()


def test_22_cli_missing_ids_fails_before_network():
    out = io.StringIO()
    with patch("scripts.cj_shopify_mapping_readonly.CJAuthClient") as cj:
        with redirect_stdout(out):
            assert main(["--read", "--pid", PID]) == 2
        cj.assert_not_called()
    assert "BLOCKED" in out.getvalue()


def test_23_cli_invalid_shopify_gid_fails_before_network():
    out = io.StringIO()
    with patch("scripts.cj_shopify_mapping_readonly.CJAuthClient") as cj:
        with redirect_stdout(out):
            assert main(["--pid", PID, "--vid", VID, "--read", "--shopify-variant-id", "oops"]) == 2
        cj.assert_not_called()


def test_24_cli_rejects_extra_list_args():
    out = io.StringIO()
    with redirect_stdout(out):
        assert main(["--list-shopify", "--pid", PID]) == 2
    assert "BLOCKED" in out.getvalue()


def test_25_cli_output_does_not_claim_mapping(tmp_path):
    path = database(tmp_path / "v1.db", sku="AUTO-Cap-001")
    out = io.StringIO()
    from config import settings
    with patch.object(settings, "DATABASE_PATH", path), \
         patch("scripts.cj_shopify_mapping_readonly.CJAuthClient") as auth, \
         patch("shopify.client.ShopifyClient") as shopify, \
         patch("scripts.cj_shopify_mapping_readonly.JsonSupplierMappingLoader") as loader:
        auth.return_value.__enter__.return_value = object()
        loader.return_value.load_registry.return_value.list_mappings.return_value = ()
        shopify.return_value = FakeShopify()
        with patch("scripts.cj_shopify_mapping_readonly.CJCatalogService", return_value=FakeCJ()):
            with redirect_stdout(out):
                assert main(["--pid", PID, "--vid", VID, "--read"]) == 0
    assert "NO_EXACT_SKU_MATCH" in out.getvalue()
    assert "SHOPIFY WRITE AUTHORIZED: False" in out.getvalue()


def test_26_constant_query_is_read_only():
    assert "productVariant(id: $id)" in SHOPIFY_VARIANT_REVIEW_QUERY
    assert "mutation" not in SHOPIFY_VARIANT_REVIEW_QUERY.lower()
