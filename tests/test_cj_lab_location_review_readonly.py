"""Offline tests of the exact shop/item/location review boundary."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone, timedelta

import pytest

from test_cj_bounded_test_plan_readonly import report, NOW
from supplier.lifecycle.cj_lab_location_review import (
    SHOP, DOMAIN, LOCATION, VID, SKU, VARIANT, ITEM, PRODUCT,
    LabLocationError, review_lab_location, validate_scope,
)
from supplier.batch.live_store_identity import SHOP_IDENTITY_QUERY
from supplier.execution.readback import INVENTORY_READBACK_QUERY
from supplier.mapping.cj_shopify_review import SHOPIFY_VARIANT_REVIEW_QUERY
from supplier.discovery.service import ACCESS_SCOPES_QUERY
import scripts.cj_lab_location_review_readonly as app


class FakeShop:
    store_domain = DOMAIN
    def __init__(self):
        self.calls = []
        self.shop = {'shop': {'id': SHOP, 'myshopifyDomain': DOMAIN}}
        self.scopes = {'currentAppInstallation': {'accessScopes': [{'handle': 'read_inventory'}, {'handle': 'write_inventory'}]}}
        self.variant = {'productVariant': {'id': VARIANT, 'sku': SKU, 'inventoryQuantity': 0,
            'product': {'id': PRODUCT, 'status': 'DRAFT'}, 'inventoryItem': {'id': ITEM, 'tracked': True}}}
        self.level = {'inventoryItem': {'id': ITEM, 'sku': SKU, 'tracked': True,
            'inventoryLevel': {'isActive': True, 'location': {'id': LOCATION, 'isActive': True},
            'quantities': [{'name': 'available', 'quantity': 0}]}}}
        self.drift = False
    def graphql(self, query, variables):
        self.calls.append(query)
        if query == SHOP_IDENTITY_QUERY: return deepcopy(self.shop)
        if query == ACCESS_SCOPES_QUERY: return deepcopy(self.scopes)
        if query == SHOPIFY_VARIANT_REVIEW_QUERY:
            assert variables == {'id': VARIANT}
            return deepcopy(self.variant)
        assert query == INVENTORY_READBACK_QUERY
        assert variables == {'inventoryItemId': ITEM, 'locationId': LOCATION}
        result = deepcopy(self.level)
        if self.drift and self.calls.count(query) == 2:
            result['inventoryItem']['inventoryLevel']['quantities'][0]['quantity'] = 1
        return result


def review(client=None, r=None, cap=5, now=NOW):
    return review_lab_location(report() if r is None else r, FakeShop() if client is None else client,
        location_id=LOCATION, cap=cap, now_utc=now)


def test_positive_and_stable_fingerprint():
    c = FakeShop(); a = review(c)
    assert (a.baseline_available, a.managed_observed, a.review_quantity, a.hypothetical_quantity) == (0,25,23,5)
    assert a.shopify_target_generated is a.shopify_write_authorized is a.inventory_authority_verified is False
    assert len(a.review_sha256) == 64 and a.review_sha256 == review().review_sha256
    assert a.review_sha256 != review(cap=4).review_sha256
    assert c.calls.count(INVENTORY_READBACK_QUERY) == 2 and c.calls.count(SHOP_IDENTITY_QUERY) == 2


@pytest.mark.parametrize('vid, loc, cap', [('wrong', LOCATION,5),(VID,'wrong',5),(VID,LOCATION,0),
    (VID,LOCATION,6),(VID,LOCATION,True),(VID,LOCATION,'5')])
def test_invalid_scope(vid, loc, cap):
    with pytest.raises(LabLocationError): validate_scope(vid=vid, location_id=loc, cap=cap)


@pytest.mark.parametrize('change', [{'shop_id':'wrong'},{'cj_pid':'wrong'},{'sku':'wrong'},
    {'shopify_variant_id':'wrong'},{'shopify_inventory_item_id':'wrong'},{'origin':'CN'},{'destination':'CO'}])
def test_report_scope_rejected_before_network(change):
    c = FakeShop()
    with pytest.raises(LabLocationError): review(c, replace(report(), **change))
    assert c.calls == []


@pytest.mark.parametrize('managed, factory', [(0,29390),(2,0)])
def test_ineligible_before_shopify_network(managed, factory):
    c = FakeShop()
    with pytest.raises(LabLocationError): review(c, report(managed, factory))
    assert c.calls == []


def test_old_retrieval():
    c = FakeShop()
    with pytest.raises(LabLocationError): review(c, now=NOW+timedelta(minutes=3))
    assert c.calls == []


def test_wrong_shop():
    c = FakeShop(); c.shop['shop']['id'] = 'gid://shopify/Shop/1'
    with pytest.raises(LabLocationError): review(c)
    assert c.calls == [SHOP_IDENTITY_QUERY]


def test_missing_write_scope():
    c = FakeShop(); c.scopes['currentAppInstallation']['accessScopes'].pop()
    with pytest.raises(LabLocationError): review(c)


@pytest.mark.parametrize('path, value', [(['sku'],'wrong'),(['inventoryQuantity'],1),
    (['inventoryQuantity'],False),(['product','status'],'ACTIVE'),(['product','id'],'wrong'),
    (['inventoryItem','tracked'],False),(['inventoryItem','id'],'wrong')])
def test_variant_drift(path, value):
    c=FakeShop(); node=c.variant['productVariant']
    for key in path[:-1]: node=node[key]
    node[path[-1]]=value
    with pytest.raises(LabLocationError): review(c)


@pytest.mark.parametrize('path, value', [(['sku'],'wrong'),(['id'],'wrong'),(['tracked'],False),
    (['inventoryLevel','isActive'],False),(['inventoryLevel','location','id'],'wrong'),
    (['inventoryLevel','location','isActive'],False),(['inventoryLevel','quantities'],[]),
    (['inventoryLevel','quantities'],[{'name':'available','quantity':1}]),
    (['inventoryLevel','quantities'],[{'name':'available','quantity':False}]),
    (['inventoryLevel','quantities'],[{'name':'available','quantity':0}]*2)])
def test_level_drift(path, value):
    c=FakeShop(); node=c.level['inventoryItem']
    for key in path[:-1]: node=node[key]
    node[path[-1]]=value
    with pytest.raises(LabLocationError): review(c)


def test_second_read_drift():
    c=FakeShop(); c.drift=True
    with pytest.raises(LabLocationError): review(c)


ARGS=['--vid',VID,'--location-id',LOCATION,'--max-test-units','5']
def test_cli_no_read(monkeypatch, capsys):
    monkeypatch.setattr(app,'load_linked_report',lambda **kw: pytest.fail('network'))
    assert app.main(ARGS)==0 and 'NOT RUN' in capsys.readouterr().out


def test_cli_success(monkeypatch,capsys):
    # The test report helper computes reviews at its fixed NOW; use fixed time in the policy.
    monkeypatch.setattr(app,'load_linked_report',lambda **kw: report())
    monkeypatch.setattr(app,'make_shopify_client',FakeShop)
    monkeypatch.setattr(app,'review_lab_location',lambda r,c,**kw: review_lab_location(r,c,now_utc=NOW,**kw))
    assert app.main(ARGS+['--read'])==0
    out=capsys.readouterr().out
    assert 'LAB_LOCATION_REVIEW_READY' in out and 'SHOPIFY WRITE AUTHORIZED: False' in out


def test_cli_bad_scope(monkeypatch,capsys):
    monkeypatch.setattr(app,'load_linked_report',lambda **kw: pytest.fail('network'))
    assert app.main(['--vid','bad',*ARGS[2:],'--read'])==2
    assert 'BLOCKED' in capsys.readouterr().out


def test_cli_no_execute():
    with pytest.raises(SystemExit): app.main(ARGS+['--execute'])
