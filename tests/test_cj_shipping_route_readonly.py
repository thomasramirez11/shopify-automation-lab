"""Offline V2.8D/6 acceptance tests: no real CJ/Shopify HTTP, no DB writes."""
from __future__ import annotations

import io
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from supplier.adapters.cj_auth import CJAuthClient, CJAuthError
from supplier.adapters.cj_catalog import CJStockObservation, CJWarehouseStock, CJVariant
from supplier.policies.cj_shipping_route import (
    CJShippingReviewError, CJShippingStatus, normalize_shipping_methods,
    evaluate_shipping, inspect_cj_shipping_route,
)
from scripts.cj_shipping_route_readonly import main

PID, VID, SKU = '1414489309330935808', '1414489310727639040', 'CJBQ121119301AZ'
NOW = datetime(2026, 12, 1, 1, 15, tzinfo=timezone.utc)


def stock(*, managed=0, factory=29390, country='CN', area='1', vid=VID, at=NOW):
    return CJStockObservation(vid, at, (CJWarehouseStock(
        vid, area, 'China Warehouse', country,
        managed + factory, managed, factory,
    ),))


def methods(*names):
    return [{'logisticsName': name} for name in names]


def evaluate(obs=None, ms=None, *, sku=SKU, origin='CN', destination='CO', now=NOW):
    return evaluate_shipping(obs or stock(), sku=sku, origin=origin,
                             destination=destination, raw_methods=ms if ms is not None else methods('Test Carrier'), now_utc=now)


class FakeCatalog:
    def __init__(self, variants=None, observation=None):
        self.rows = variants if variants is not None else (CJVariant(PID, VID, SKU, 'Cyan Cap'),)
        self.observation = observation if observation is not None else stock()
        self.calls = []
    def variants(self, pid):
        self.calls.append(('variants', pid))
        return self.rows
    def stock(self, vid):
        self.calls.append(('stock', vid))
        return self.observation


class FakeLogistics:
    def __init__(self, data=None):
        self.data = data if data is not None else methods('Test Carrier')
        self.calls = []
    def shipping_methods_lookup(self, **kwargs):
        self.calls.append(kwargs)
        return self.data


def test_01_real_factory_only_observation_remains_blocked():
    review = evaluate()
    assert review.status == CJShippingStatus.FACTORY_ONLY_ROUTE_LISTED
    assert review.cj_managed_units == 0
    assert review.factory_reported_units == 29390
    assert review.shopify_target_quantity is None
    assert review.shopify_write_authorized is False


def test_02_managed_stock_does_not_authorize_writes():
    review = evaluate(stock(managed=50, factory=100))
    assert review.status == CJShippingStatus.CJ_MANAGED_ROUTE_REVIEW
    assert review.cj_managed_units == 50
    assert not review.inventory_ownership_verified
    assert not review.fulfillment_guaranteed
    assert not review.shopify_mapping_verified
    assert not review.shopify_write_authorized


def test_03_missing_routes_blocks():
    r = evaluate(ms=[])
    assert r.status == CJShippingStatus.NO_METHODS_REPORTED
    assert r.names == ()


def test_04_missing_origin_warehouse_blocks():
    r = evaluate(stock(country='US'))
    assert r.status == CJShippingStatus.NO_ORIGIN_WAREHOUSE
    assert r.cj_managed_units == 0


def test_05_stale_retrieval_does_not_count_as_fresh():
    r = evaluate(stock(at=NOW-timedelta(hours=1)))
    assert r.status == CJShippingStatus.STALE_OBSERVATION


def test_06_inconsistent_provider_data_is_rejected():
    fake = stock()
    invalid = CJStockObservation(VID, NOW, (CJWarehouseStock(VID, '1', 'CN', 'CN', 1, 3, 5),))
    with pytest.raises(CJShippingReviewError, match='breakdown'):
        evaluate(invalid)


def test_07_no_source_timestamp_or_authority_inferred():
    r = evaluate(stock(managed=100, factory=5))
    assert not r.source_timestamp_verified
    assert r.shopify_target_quantity is None


@pytest.mark.parametrize('bad', ['', 'COl', 'co', '123', 'C0', 'U', 'US ', True, None])
def test_08_malformed_destination_fails_closed(bad):
    with pytest.raises(CJShippingReviewError):
        evaluate(destination=bad)


@pytest.mark.parametrize('bad', ['', 'cn', 'CN ', '1B', None])
def test_09_bad_origin_fails_closed(bad):
    with pytest.raises(CJShippingReviewError):
        evaluate(origin=bad)


@pytest.mark.parametrize('bad', ['', 'bad sku', 'a'*201, None, True])
def test_10_bad_sku_fails_closed(bad):
    with pytest.raises(CJShippingReviewError):
        evaluate(sku=bad)


@pytest.mark.parametrize('invalid', [None, {}, 'oops', [None], [{'notName': 'A'}],
                                      methods('same', 'Same'), methods('bad\nmethod'),
                                      [{'logisticsName': ' '}]])
def test_11_untrusted_methods_fail_closed(invalid):
    with pytest.raises(CJShippingReviewError):
        normalize_shipping_methods(invalid)


def test_12_method_list_is_bounded():
    with pytest.raises(CJShippingReviewError):
        normalize_shipping_methods(methods(*[f'method-{i}' for i in range(41)]))


def test_13_valid_multiple_shipping_methods():
    r = evaluate(ms=methods('CJPacket', 'Regional Carrier'))
    assert r.names == ('CJPacket', 'Regional Carrier')


def test_14_product_variant_identity_verified_before_route_lookup():
    catalog = FakeCatalog()
    logistics = FakeLogistics()
    with patch('supplier.policies.cj_shipping_route.review_cj_stock') as policy:
        # Avoid actual current clock mismatch: allow real policy using a fresh clock.
        from supplier.policies.cj_stock_eligibility import review_cj_stock
        policy.side_effect = lambda obs, p, now_utc=None: review_cj_stock(obs, p, now_utc=NOW)
        r = inspect_cj_shipping_route(catalog=catalog, logistics=logistics,
                                      pid=PID, vid=VID, origin='CN', destination='CO')
    assert r.sku == SKU
    assert catalog.calls == [('variants', PID), ('stock', VID)]
    assert logistics.calls == [{'sku': SKU, 'origin': 'CN', 'destination': 'CO'}]


def test_15_wrong_pid_vid_pair_prevents_inventory_and_shipping():
    catalog = FakeCatalog(variants=(CJVariant(PID, '999999999999', 'WRONGSKU', 'Other'),))
    logistics = FakeLogistics()
    with pytest.raises(CJShippingReviewError, match='does not belong'):
        inspect_cj_shipping_route(catalog=catalog, logistics=logistics,
                                  pid=PID, vid=VID, origin='CN', destination='CO')
    assert catalog.calls == [('variants', PID)]
    assert logistics.calls == []


def test_16_no_origin_prevents_shipping_post():
    catalog = FakeCatalog(observation=stock(country='US'))
    logistics = FakeLogistics()
    r = inspect_cj_shipping_route(catalog=catalog, logistics=logistics,
                                  pid=PID, vid=VID, origin='CN', destination='CO')
    assert r.status == CJShippingStatus.NO_ORIGIN_WAREHOUSE
    assert logistics.calls == []


def test_17_cli_without_read_makes_no_network_call():
    output = io.StringIO()
    with patch('scripts.cj_shipping_route_readonly.CJAuthClient') as auth:
        with redirect_stdout(output):
            assert main(['--pid', PID, '--vid', VID, '--origin', 'CN', '--destination', 'CO']) == 0
        auth.assert_not_called()
    assert 'NOT RUN' in output.getvalue()


def test_18_cli_missing_arg_does_not_connect():
    output = io.StringIO()
    with patch('scripts.cj_shipping_route_readonly.CJAuthClient') as auth:
        with redirect_stdout(output):
            assert main(['--pid', PID, '--vid', VID, '--origin', 'CN', '--read']) == 2
        auth.assert_not_called()
    assert 'BLOCKED' in output.getvalue()


def test_19_cli_invalid_country_does_not_connect():
    output = io.StringIO()
    with patch('scripts.cj_shipping_route_readonly.CJAuthClient') as auth:
        with redirect_stdout(output):
            assert main(['--pid', PID, '--vid', VID, '--origin', 'CN', '--destination', 'co', '--read']) == 2
        auth.assert_not_called()


class FakeCliClient:
    calls = []
    def __init__(self, *, api_key):
        assert api_key == 'INJECTED-FAKE-KEY'
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def catalog_get(self, path, params):
        self.calls.append((path, params))
        if path.endswith('/variant/query'):
            return [{'pid': PID, 'vid': VID, 'variantSku': SKU, 'variantNameEn': 'Cyan Cap'}]
        if path.endswith('/stock/queryByVid'):
            return [{'vid': VID, 'areaId': 1, 'areaEn': 'China Warehouse', 'countryCode': 'CN',
                     'totalInventoryNum': 29390, 'cjInventoryNum': 0, 'factoryInventoryNum': 29390}]
        raise AssertionError('No other GET permitted')
    def shipping_methods_lookup(self, **kwargs):
        self.calls.append(('shipping', kwargs))
        return methods('Test Carrier')


def test_20_cli_offline_synthetic_path(monkeypatch):
    monkeypatch.setenv('CJ_API_KEY', 'INJECTED-FAKE-KEY')
    FakeCliClient.calls = []
    output = io.StringIO()
    with patch('scripts.cj_shipping_route_readonly.CJAuthClient', FakeCliClient):
        with redirect_stdout(output):
            assert main(['--pid', PID, '--vid', VID, '--origin', 'CN', '--destination', 'CO', '--read']) == 0
    out = output.getvalue()
    assert 'FACTORY_ONLY_ROUTE_LISTED' in out
    assert 'SHOPIFY TARGET GENERATED: False' in out
    assert 'INJECTED-FAKE-KEY' not in out
    assert len(FakeCliClient.calls) == 3


def test_21_auth_client_blocks_order_mutations():
    cj = CJAuthClient(api_key='fake-key', sleep=lambda _: None)
    with pytest.raises(CJAuthError, match='not allowed'):
        cj._request('POST', '/api2.0/v1/shopping/order/create', payload={'item': 'xyz'}, access_token='fake')


def test_22_auth_client_blocks_inventory_mutations():
    cj = CJAuthClient(api_key='fake-key', sleep=lambda _: None)
    with pytest.raises(CJAuthError, match='not allowed'):
        cj._request('POST', '/api2.0/v1/product/stock/update', payload={'qty': 10}, access_token='fake')


def test_23_auth_client_requires_valid_method_payload():
    cj = CJAuthClient(api_key='fake-key', sleep=lambda _: None)
    with pytest.raises(CJAuthError, match='not authorized'):
        cj._request('POST', '/api2.0/v1/logistic/getAvailableLogistics', payload={'sku': SKU, 'startCountryCode': 'CN'}, access_token='fake')


def test_24_shipping_client_uses_approved_query_post():
    cj = CJAuthClient(api_key='fake-key', sleep=lambda _: None)
    calls = []
    cj.get_access_token = lambda: 'fake-token'
    def spy(method, path, *, payload, access_token):
        calls.append((method, path, payload, access_token))
        return methods('Carrier')
    cj._request = spy
    assert cj.shipping_methods_lookup(sku=SKU, origin='CN', destination='CO') == methods('Carrier')
    assert calls == [('POST', '/api2.0/v1/logistic/getAvailableLogistics',
                      {'sku': SKU, 'startCountryCode': 'CN', 'destCountryCode': 'CO', 'platform': 'shopify'}, 'fake-token')]


def test_25_shipping_client_rejects_non_list_payload():
    cj = CJAuthClient(api_key='fake-key', sleep=lambda _: None)
    cj.get_access_token = lambda: 'fake-token'
    cj._request = lambda *args, **kwargs: {'unexpected': 'object'}
    with pytest.raises(CJAuthError, match='invalid structure'):
        cj.shipping_methods_lookup(sku=SKU, origin='CN', destination='CO')


def test_26_cli_cj_failure_sanitized(monkeypatch):
    monkeypatch.setenv('CJ_API_KEY', 'INJECTED-FAKE-KEY')
    out = io.StringIO()
    with patch('scripts.cj_shipping_route_readonly.CJAuthClient', side_effect=CJAuthError('CJ API refused request (code 1605002).')):
        with redirect_stdout(out):
            assert main(['--pid', PID, '--vid', VID, '--origin', 'CN', '--destination', 'CO', '--read']) == 2
    assert '1605002' in out.getvalue()
    assert 'INJECTED-FAKE-KEY' not in out.getvalue()


def test_27_unknown_sku_never_assumed_from_product_search():
    cat = FakeCatalog(variants=(CJVariant(PID, VID, 'OTHER-PRODUCT', 'Foo'),))
    log = FakeLogistics()
    with patch('supplier.policies.cj_shipping_route.review_cj_stock') as policy:
        from supplier.policies.cj_stock_eligibility import review_cj_stock
        policy.side_effect = lambda obs, p, now_utc=None: review_cj_stock(obs, p, now_utc=NOW)
        result = inspect_cj_shipping_route(catalog=cat, logistics=log, pid=PID, vid=VID, origin='CN', destination='CO')
    assert result.sku == 'OTHER-PRODUCT'  # From authenticated variants for THIS PID/VID.
    assert log.calls[0]['sku'] == 'OTHER-PRODUCT'


def test_28_multiple_warehouses_same_origin_does_not_take_factory_into_managed():
    obs = CJStockObservation(VID, NOW, (
        CJWarehouseStock(VID, '1', 'CN A', 'CN', 120, 20, 100),
        CJWarehouseStock(VID, '2', 'CN B', 'CN', 50, 0, 50),
    ))
    report = evaluate(obs)
    assert report.cj_managed_units == 20
    assert report.factory_reported_units == 150
    assert report.shopify_target_quantity is None


def test_29_real_data_cannot_be_mapped_to_unrelated_shopify_item():
    result = evaluate()
    assert not result.shopify_mapping_verified
    assert not hasattr(result, 'shopify_variant_id')


def test_30_provider_untrusted_terminal_control_rejected():
    with pytest.raises(CJShippingReviewError):
        normalize_shipping_methods([{'logisticsName': '\x1b[31mFake Method'}])
