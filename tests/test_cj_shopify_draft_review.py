"""V2.8D/8: draft-only mapping inspection; no Shopify/SQLite mutations."""
from __future__ import annotations

import io
import sqlite3
from contextlib import redirect_stdout

import pytest

from scripts.cj_shopify_mapping_readonly import main as cli_main
from supplier.adapters.cj_catalog import CJVariant
from supplier.mapping.cj_shopify_review import (
    CJShopifyReviewError, MappingReviewStatus, SHOPIFY_VARIANT_REVIEW_QUERY,
    read_v1_variant_snapshot, review_cj_shopify_candidate,
)

PID = '1414489309330935808'
VID = '1414489310727639040'
SKU = 'CJBQ121119301AZ'
SHOP_ID = 'gid://shopify/Shop/102740558196'
DOMAIN = 'cpmczv-rh.myshopify.com'
VARIANT_ID = 'gid://shopify/ProductVariant/987650'
ITEM_ID = 'gid://shopify/InventoryItem/987650'


class CJ:
    def __init__(self, sku=SKU):
        self.calls = []
        self.sku = sku

    def variants(self, pid):
        self.calls.append(pid)
        return (CJVariant(PID, VID, self.sku, "Men's Military Cap Cyan One size"),)


class Shopify:
    store_domain = DOMAIN

    def __init__(self, *, status='DRAFT', qty=0, sku=SKU, tracked=True,
                 shop_id=SHOP_ID, product_id='gid://shopify/Product/100'):
        self.status = status
        self.qty = qty
        self.sku = sku
        self.tracked = tracked
        self.shop_id = shop_id
        self.product_id = product_id
        self.calls = []

    def graphql(self, query, variables=None):
        assert 'mutation' not in query.lower()
        self.calls.append((query, variables))
        if 'ShopifyAutomationLabStoreIdentity' in query:
            return {'shop': {'id': self.shop_id, 'myshopifyDomain': DOMAIN}}
        if query == SHOPIFY_VARIANT_REVIEW_QUERY:
            assert variables == {'id': VARIANT_ID}
            return {'productVariant': {
                'id': VARIANT_ID, 'sku': self.sku, 'title': 'Default Title',
                'inventoryQuantity': self.qty,
                'product': {'id': self.product_id, 'title': 'LAB TEST CJ Cyan Cap', 'status': self.status},
                'inventoryItem': {'id': ITEM_ID, 'tracked': self.tracked},
            }}
        raise AssertionError('unexpected Shopify query')


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / 'v1.db'
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE sync_runs(id INTEGER PRIMARY KEY, status TEXT, completed_at TEXT);
            CREATE TABLE variants(shopify_variant_id TEXT PRIMARY KEY, sku TEXT, title TEXT,
                                  inventory_item_id TEXT, synced_at TEXT);
        ''')
        db.execute("INSERT INTO sync_runs VALUES(78,'success','2026-12-02 17:30:00')")
        db.execute('INSERT INTO variants VALUES(?,?,?,?,?)',
                   (VARIANT_ID, SKU, 'Default Title', ITEM_ID, '2026-12-02 17:30:00'))
    return read_v1_variant_snapshot(path)


def run_review(snapshot, *, cj=None, shop=None, allow_draft=True, shopify_variant_id=None):
    return review_cj_shopify_candidate(
        catalog=cj or CJ(), client=shop or Shopify(), snapshot=snapshot,
        cj_pid=PID, cj_vid=VID, expected_shop_id=SHOP_ID, expected_domain=DOMAIN,
        shopify_variant_id=shopify_variant_id, allow_draft=allow_draft,
    )


def test_01_safe_zero_inventory_draft_is_human_review_only(snapshot):
    shop = Shopify()
    result = run_review(snapshot, shop=shop)
    assert result.status == MappingReviewStatus.DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW
    assert result.shopify_product_status == 'DRAFT'
    assert result.shopify_sku == SKU
    assert result.sku_exact
    assert not result.mapping_verified
    assert not result.inventory_ownership_verified
    assert not result.shopify_write_authorized
    assert result.shopify_target_quantity is None
    assert len(shop.calls) == 2


def test_02_draft_requires_explicit_opt_in(snapshot):
    with pytest.raises(CJShopifyReviewError, match='not active'):
        run_review(snapshot, allow_draft=False)


@pytest.mark.parametrize('qty', [1, 42, -1, None, '0', True, 0.0])
def test_03_draft_quantity_must_be_exact_integer_zero(snapshot, qty):
    with pytest.raises(CJShopifyReviewError, match='exactly zero'):
        run_review(snapshot, shop=Shopify(qty=qty))


def test_04_inactive_or_archived_is_never_allowed(snapshot):
    with pytest.raises(CJShopifyReviewError, match='not active'):
        run_review(snapshot, shop=Shopify(status='ARCHIVED'))


def test_05_active_keeps_original_review_status(snapshot):
    result = run_review(snapshot, shop=Shopify(status='ACTIVE'), allow_draft=True)
    assert result.status == MappingReviewStatus.HUMAN_PRODUCT_IDENTITY_REVIEW
    assert result.shopify_product_status == 'ACTIVE'


def test_06_draft_requires_inventory_tracking(snapshot):
    with pytest.raises(CJShopifyReviewError, match='tracking'):
        run_review(snapshot, shop=Shopify(tracked=False))


def test_07_draft_sku_mismatch_is_blocked_before_variant_network_call(snapshot):
    from dataclasses import replace
    altered = replace(snapshot, variants=(replace(snapshot.variants[0], sku='OTHER-SKU'),))
    shop = Shopify(sku='OTHER-SKU')
    with pytest.raises(CJShopifyReviewError, match='exact CJ and Shopify SKU'):
        run_review(altered, shop=shop, shopify_variant_id=VARIANT_ID)
    assert len(shop.calls) == 1  # identity only


def test_08_wrong_shop_identity_is_blocked_before_supplier_read(snapshot):
    cj = CJ()
    with pytest.raises(CJShopifyReviewError, match='pinned'):
        run_review(snapshot, cj=cj, shop=Shopify(shop_id='gid://shopify/Shop/999'))
    assert cj.calls == []


def test_09_exact_explicit_variant_allowed_only_as_draft_review(snapshot):
    result = run_review(snapshot, shopify_variant_id=VARIANT_ID)
    assert result.status == MappingReviewStatus.DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW


def test_10_draft_review_flag_requires_boolean(snapshot):
    with pytest.raises(CJShopifyReviewError, match='boolean'):
        run_review(snapshot, allow_draft='true')


def test_11_query_contains_readonly_inventory_quantity():
    assert 'inventoryQuantity' in SHOPIFY_VARIANT_REVIEW_QUERY
    assert 'mutation' not in SHOPIFY_VARIANT_REVIEW_QUERY.lower()


def test_12_cli_draft_flag_without_read_fails_closed():
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        status = cli_main(['--allow-draft'])
    assert status == 2
    assert 'requires --read' in buffer.getvalue()


def test_13_cli_draft_flag_for_local_list_fails_closed():
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        status = cli_main(['--list-shopify', '--allow-draft'])
    assert status == 2
    assert 'BLOCKED' in buffer.getvalue()


def test_14_readonly_review_does_not_modify_snapshot_database(tmp_path):
    path = tmp_path / 'v1.db'
    with sqlite3.connect(path) as db:
        db.executescript('''
          CREATE TABLE sync_runs(id INTEGER PRIMARY KEY,status TEXT,completed_at TEXT);
          CREATE TABLE variants(shopify_variant_id TEXT PRIMARY KEY,sku TEXT,title TEXT,inventory_item_id TEXT,synced_at TEXT);
        ''')
        db.execute("INSERT INTO sync_runs VALUES(78,'success','2026-12-02 17:30:00')")
        db.execute('INSERT INTO variants VALUES(?,?,?,?,?)',
                   (VARIANT_ID, SKU, 'Default Title', ITEM_ID, '2026-12-02 17:30:00'))
    before = path.read_bytes()
    run_review(read_v1_variant_snapshot(path))
    assert path.read_bytes() == before
