"""V2.8D/10: offline tests of one combined, no-write supplier link report."""
from __future__ import annotations

import io
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from supplier.adapters.cj_catalog import CJStockObservation, CJWarehouseStock
from supplier.lifecycle.cj_linked_readonly import (
    CJLinkedStatus, CJLinkedReadError, inspect_attested_cj_draft,
)
from supplier.mapping.cj_shopify_review import (
    CJShopifyCandidateReport, MappingReviewStatus, V1ShopifyVariant, V1VariantSnapshot,
)
from supplier.mapping.cj_test_attestation import (
    StoredDraftTestMapping, create_draft_test_evidence, fingerprint,
)
from scripts.cj_linked_supplier_report_readonly import main as cli_main

SHOP_ID = 'gid://shopify/Shop/102740558196'
DOMAIN = 'cpmczv-rh.myshopify.com'
PID = '1414489309330935808'
VID = '1414489310727639040'
SKU = 'CJBQ121119301AZ'
VAR = 'gid://shopify/ProductVariant/57167516926324'
ITEM = 'gid://shopify/InventoryItem/58070026289524'
NAME = "Men's Military Cap Cyan One size"
DRAFT = 'LAB TEST-CJ Military Cap Cyan (NOT FOR SALE)'
NOW = datetime(2026, 12, 2, 22, 55, tzinfo=timezone.utc)


@pytest.fixture
def snapshot():
    return V1VariantSnapshot(78, '2026-12-02 22:34:22',
        (V1ShopifyVariant(VAR, SKU, 'one size', ITEM, '2026-12-02 22:34:22'),))


@pytest.fixture
def fresh():
    return CJShopifyCandidateReport(
        status=MappingReviewStatus.DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW,
        cj_pid=PID, cj_vid=VID, cj_sku=SKU, cj_name=NAME,
        shopify_variant_id=VAR, shopify_sku=SKU, shopify_title='one size',
        shopify_product_title=DRAFT, sku_exact=True, v1_sync_run=78,
        shop_id=SHOP_ID, shopify_product_status='DRAFT',
    )


@pytest.fixture
def stored(snapshot, fresh):
    e = create_draft_test_evidence(report=fresh, snapshot=snapshot, shop_domain=DOMAIN)
    return StoredDraftTestMapping(evidence=e, evidence_sha256=fingerprint(e),
                                  attested_at_utc='2026-12-02T22:50:00+00:00')


class FakeCatalog:
    def __init__(self, observation):
        self.observation = observation
        self.calls = []
    def stock(self, vid):
        self.calls.append(('stock', vid))
        return self.observation


class FakeRoute:
    def __init__(self, names=None):
        self.names = names if names is not None else [{'logisticsName':'CJPacket Postal'}]
        self.calls = []
    def shipping_methods_lookup(self, **kwargs):
        self.calls.append(kwargs)
        return self.names


def observation(managed=0, factory=29390, *, vid=VID, country='CN', at=NOW):
    return CJStockObservation(vid, at, (CJWarehouseStock(
        vid, '1', 'China Warehouse', country, managed+factory, managed, factory,
    ),))


def execute(*, stored, snapshot, fresh, obs=None, route=None,
            vid=VID, origin='CN', destination='CO', now=NOW, shop_id=SHOP_ID,
            domain=DOMAIN, rows=None):
    catalog = FakeCatalog(obs if obs is not None else observation())
    logistics = route or FakeRoute()
    with patch('supplier.lifecycle.cj_linked_readonly.review_cj_shopify_candidate', return_value=fresh) as reviewer:
        result = inspect_attested_cj_draft(
            rows=(stored,) if rows is None else rows,
            snapshot=snapshot, catalog=catalog, shopify_client=object(),
            logistics=logistics, active_mappings=(), vid=vid, origin=origin,
            destination=destination, expected_shop_id=shop_id,
            expected_domain=domain, now_utc=now,
        )
    return result, catalog, logistics, reviewer


def test_01_actual_factory_only_cap_classifies_without_target(stored, snapshot, fresh):
    r, catalog, logistics, reviewer = execute(stored=stored, snapshot=snapshot, fresh=fresh)
    assert r.status is CJLinkedStatus.FACTORY_ONLY_NO_TARGET
    assert r.shopify_target_quantity is None and r.shopify_write_authorized is False
    assert r.mapping_active is False
    assert r.stock.warehouses[0].factory_reported == 29390
    assert r.stock.warehouses[0].cj_managed == 0
    assert r.shipping.names == ('CJPacket Postal',)
    assert catalog.calls == [('stock', VID)]
    assert logistics.calls == [{'sku':SKU,'origin':'CN','destination':'CO'}]
    reviewer.assert_called_once()
    assert reviewer.call_args.kwargs['allow_draft'] is True
    assert reviewer.call_args.kwargs['shopify_variant_id'] == VAR


def test_02_positive_cj_managed_is_still_review_only(stored, snapshot, fresh):
    r, *_ = execute(stored=stored, snapshot=snapshot, fresh=fresh,
                    obs=observation(managed=100, factory=0))
    assert r.status is CJLinkedStatus.CJ_MANAGED_REVIEW_ONLY
    assert r.stock.warehouses[0].preview_cj_only == 50
    assert r.shopify_target_quantity is None and r.shopify_write_authorized is False
    assert r.inventory_authority_verified is False


def test_03_zero_stock_is_not_a_shopify_target(stored, snapshot, fresh):
    r, *_ = execute(stored=stored, snapshot=snapshot, fresh=fresh,
                    obs=observation(managed=0, factory=0))
    assert r.status is CJLinkedStatus.NO_REPORTED_STOCK_NO_TARGET
    assert r.stock.warehouses[0].preview_cj_only == 0


def test_04_no_shipping_route_blocks(stored, snapshot, fresh):
    r, *_ = execute(stored=stored, snapshot=snapshot, fresh=fresh, route=FakeRoute([]))
    assert r.status is CJLinkedStatus.NO_ROUTE_NO_TARGET


def test_05_no_origin_does_not_query_shipping(stored, snapshot, fresh):
    r, _, route, _ = execute(stored=stored, snapshot=snapshot, fresh=fresh,
                             obs=observation(country='US'))
    assert r.status is CJLinkedStatus.NO_ORIGIN_NO_TARGET
    assert route.calls == []


def test_06_stale_capture_denied(stored, snapshot, fresh):
    r, *_ = execute(stored=stored, snapshot=snapshot, fresh=fresh,
                    obs=observation(at=NOW-timedelta(hours=2)))
    assert r.status is CJLinkedStatus.STALE_RETRIEVAL_NO_TARGET


def test_07_stored_attestation_sha_preserved(stored, snapshot, fresh):
    r, *_ = execute(stored=stored, snapshot=snapshot, fresh=fresh)
    assert r.stored_evidence_sha256 == fingerprint(stored.evidence)


def test_08_no_registered_mapping_fails_before_http(stored, snapshot, fresh):
    with patch('supplier.lifecycle.cj_linked_readonly.review_cj_shopify_candidate') as review:
        with pytest.raises(CJLinkedReadError, match='Exactly one'):
            inspect_attested_cj_draft(rows=(), snapshot=snapshot,
                catalog=FakeCatalog(observation()), shopify_client=object(),
                logistics=FakeRoute(), active_mappings=(), vid=VID,
                origin='CN', destination='CO', expected_shop_id=SHOP_ID,
                expected_domain=DOMAIN, now_utc=NOW)
        review.assert_not_called()


@pytest.mark.parametrize('bad', ['', 'hello', '12', '9'*31, None, 123])
def test_09_bad_vid_fails_closed(stored, snapshot, fresh, bad):
    with pytest.raises(CJLinkedReadError):
        execute(stored=stored, snapshot=snapshot, fresh=fresh, vid=bad)


def test_10_duplicate_registry_record_fails(stored, snapshot, fresh):
    with pytest.raises(CJLinkedReadError, match='Exactly one'):
        execute(stored=stored, snapshot=snapshot, fresh=fresh, rows=(stored, stored))


def test_11_wrong_store_fails(stored, snapshot, fresh):
    with pytest.raises(CJLinkedReadError, match='pinned-store'):
        execute(stored=stored, snapshot=snapshot, fresh=fresh,
                shop_id='gid://shopify/Shop/9999')


def test_12_wrong_domain_fails(stored, snapshot, fresh):
    with pytest.raises(CJLinkedReadError, match='pinned-store'):
        execute(stored=stored, snapshot=snapshot, fresh=fresh, domain='other.myshopify.com')


@pytest.mark.parametrize('changes', [
    {'active_for_supplier_sync':True}, {'shopify_write_authorized':True},
    {'inventory_authority':'CJ'}, {'shopify_product_status':'ACTIVE'},
])
def test_13_attestation_must_be_inactive(stored, snapshot, fresh, changes):
    unsafe = replace(stored, evidence=replace(stored.evidence, **changes))
    with pytest.raises(CJLinkedReadError, match='inactive'):
        execute(stored=unsafe, snapshot=snapshot, fresh=fresh)


def test_14_conflicting_shopify_variant_attestations_refused(stored, snapshot, fresh):
    other = replace(stored, evidence=replace(stored.evidence, cj_vid='1414489310727639001'))
    with pytest.raises(CJLinkedReadError, match='Conflicting'):
        execute(stored=stored, snapshot=snapshot, fresh=fresh, rows=(stored, other))


@pytest.mark.parametrize('changes', [
    {'status':MappingReviewStatus.HUMAN_PRODUCT_IDENTITY_REVIEW},
    {'sku_exact':False}, {'shopify_product_status':'ACTIVE'},
    {'mapping_verified':True}, {'shopify_write_authorized':True},
    {'shopify_target_quantity':0},
])
def test_15_fresh_review_not_a_draft_blocks(stored, snapshot, fresh, changes):
    with pytest.raises(CJLinkedReadError, match='Draft review'):
        execute(stored=stored, snapshot=snapshot, fresh=replace(fresh, **changes))


@pytest.mark.parametrize('changes', [
    {'cj_pid':'1414489309330935801'}, {'cj_vid':'1414489310727639001'},
    {'cj_sku':'DIFFERENTSKU'}, {'cj_name':'Different Cap'},
    {'shopify_variant_id':'gid://shopify/ProductVariant/999999'},
    {'shopify_sku':'DIFFERENTSKU'}, {'shopify_product_title':'Changed product'},
    {'shop_id':'gid://shopify/Shop/999'},
])
def test_16_fresh_identity_mismatch_blocks(stored, snapshot, fresh, changes):
    with pytest.raises(CJLinkedReadError):
        execute(stored=stored, snapshot=snapshot, fresh=replace(fresh, **changes))


def test_17_v1_older_than_record_blocks(stored, snapshot, fresh):
    with pytest.raises(CJLinkedReadError, match='predates'):
        execute(stored=stored, snapshot=replace(snapshot, sync_run=77), fresh=fresh)


def test_18_newer_v1_run_is_permitted(stored, snapshot, fresh):
    r, *_ = execute(stored=stored, snapshot=replace(snapshot, sync_run=79), fresh=replace(fresh, v1_sync_run=79))
    assert r.v1_sync_run == 79


def test_19_v1_inventory_item_conflict_blocks(stored, snapshot, fresh):
    row = replace(snapshot.variants[0], inventory_item_id='gid://shopify/InventoryItem/999')
    with pytest.raises(CJLinkedReadError, match='V1 snapshot'):
        execute(stored=stored, snapshot=replace(snapshot, variants=(row,)), fresh=fresh)


def test_20_duplicate_sku_in_v1_blocks(stored, snapshot, fresh):
    extra = replace(snapshot.variants[0], variant_id='gid://shopify/ProductVariant/333')
    with pytest.raises(CJLinkedReadError, match='V1 snapshot'):
        execute(stored=stored, snapshot=replace(snapshot, variants=(*snapshot.variants, extra)), fresh=fresh)


def test_21_stock_wrong_variant_fails_closed(stored, snapshot, fresh):
    with pytest.raises(CJLinkedReadError, match='another variant'):
        execute(stored=stored, snapshot=snapshot, fresh=fresh,
                obs=observation(vid='1414489310727639999'))


@pytest.mark.parametrize('bad', ['cn', 'USA', '', None, 100])
def test_22_invalid_origin_denied(stored, snapshot, fresh, bad):
    with pytest.raises(CJLinkedReadError):
        execute(stored=stored, snapshot=snapshot, fresh=fresh, origin=bad)


def test_23_bad_shipping_method_response_sanitized(stored, snapshot, fresh):
    with pytest.raises(CJLinkedReadError, match='supplier or Shopify'):
        execute(stored=stored, snapshot=snapshot, fresh=fresh, route=FakeRoute([{'unsafe':'payload'}]))


def test_24_supplier_exception_sanitized(stored, snapshot, fresh):
    class BadCatalog:
        def stock(self, vid):
            raise RuntimeError('SECRET_API_TOKEN=do-not-echo')
    with patch('supplier.lifecycle.cj_linked_readonly.review_cj_shopify_candidate', return_value=fresh):
        with pytest.raises(CJLinkedReadError) as exc:
            inspect_attested_cj_draft(rows=(stored,), snapshot=snapshot,
                catalog=BadCatalog(), shopify_client=object(), logistics=FakeRoute(),
                active_mappings=(), vid=VID, origin='CN', destination='CO',
                expected_shop_id=SHOP_ID, expected_domain=DOMAIN, now_utc=NOW)
    assert 'SECRET' not in str(exc.value)


def test_25_cli_no_read_does_not_access_provider():
    buff=io.StringIO()
    with patch('scripts.cj_linked_supplier_report_readonly.read_test_attestations') as read:
        with redirect_stdout(buff):
            assert cli_main(['--vid',VID]) == 0
        read.assert_not_called()
    assert 'NOT RUN' in buff.getvalue()


def test_26_cli_rejects_execute():
    with pytest.raises(SystemExit) as exc:
        cli_main(['--vid',VID, '--read', '--execute'])
    assert exc.value.code == 2


def test_27_cli_bad_vid_before_db_or_network():
    with patch('scripts.cj_linked_supplier_report_readonly.read_test_attestations') as reader:
        with redirect_stdout(io.StringIO()):
            assert cli_main(['--vid','BAD-VID','--read']) == 2
        reader.assert_not_called()


def test_28_cli_renders_report_using_fake_sources(stored, snapshot, fresh, monkeypatch):
    import scripts.cj_linked_supplier_report_readonly as app
    # This CLI test fakes the normalized service call, not any live provider.
    r, *_ = execute(stored=stored, snapshot=snapshot, fresh=fresh)
    monkeypatch.setattr(app, 'read_test_attestations', lambda _: (stored,))
    monkeypatch.setattr(app, 'read_v1_variant_snapshot', lambda _: snapshot)
    monkeypatch.setattr(app, 'inspect_attested_cj_draft', lambda **kw: r)
    monkeypatch.setattr(app, 'load_dotenv', lambda *a, **kw: None)
    monkeypatch.setenv('CJ_API_KEY', 'TEST-NO-REAL-SECRET')
    monkeypatch.setenv('SHOPIFY_STORE_DOMAIN', DOMAIN)
    monkeypatch.setenv('SHOPIFY_CLIENT_ID', 'dummy')
    monkeypatch.setenv('SHOPIFY_CLIENT_SECRET', 'dummy')
    import config.settings as settings
    monkeypatch.setattr(settings, 'DATABASE_PATH', '/unused/readonly.db')
    monkeypatch.setattr(settings, 'SHOPIFY_STORE_DOMAIN', DOMAIN)
    monkeypatch.setattr(settings, 'SHOPIFY_CLIENT_ID', 'dummy')
    monkeypatch.setattr(settings, 'SHOPIFY_CLIENT_SECRET', 'dummy')
    monkeypatch.setattr(settings, 'SHOPIFY_API_VERSION', '2026-07')
    class FakeRegistry:
        def load_registry(self):
            return self
        def list_mappings(self, active_only=True):
            return ()
    monkeypatch.setattr(app, 'JsonSupplierMappingLoader', lambda *a: FakeRegistry())
    monkeypatch.setattr(app, 'CJAuthClient', lambda **kw: FakeCJContext())
    monkeypatch.setattr(app, 'CJCatalogService', lambda *a: object())
    from shopify import client
    monkeypatch.setattr(client, 'ShopifyClient', lambda **kw: object())
    out=io.StringIO()
    with redirect_stdout(out):
        assert cli_main(['--vid',VID, '--read']) == 0
    result=out.getvalue()
    assert 'FACTORY_ONLY_NO_TARGET' in result
    assert 'factory=29390' in result
    assert 'SHOPIFY WRITE AUTHORIZED: False' in result
    assert 'CJ ORDERS/INVENTORY WRITES: 0' in result


class FakeCJContext:
    def __enter__(self): return self
    def __exit__(self, *a): pass
