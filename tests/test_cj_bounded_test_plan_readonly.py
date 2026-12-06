"""Offline regressions for the bounded, non-executable CJ lab rehearsal."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from supplier.adapters.cj_catalog import CJStockObservation, CJWarehouseStock
from supplier.lifecycle.cj_linked_readonly import CJLinkedStatus, CJLinkedTestReport
from supplier.lifecycle.cj_bounded_test_plan import (
    RehearsalStatus, TestPlanError as PlanError, rehearse_inventory,
)
from supplier.policies.cj_stock_eligibility import CJStockReviewPolicy, review_cj_stock
from supplier.policies.cj_shipping_route import evaluate_shipping
import scripts.cj_bounded_test_plan_readonly as app

NOW = datetime(2026, 12, 6, 21, 59, tzinfo=timezone.utc)
VID = '1403920039480004608'
SKU = 'CJGD117239401AZ'


def report(managed=25, factory=0, *, origin='US', destination='US', names=True,
           other=True, area='2', at=NOW, second=False):
    warehouses = [CJWarehouseStock(VID, area, 'Selected Warehouse', origin,
                                  managed + factory, managed, factory)]
    if other and origin == 'US':
        warehouses.append(CJWarehouseStock(VID, '1', 'China Warehouse', 'CN', 29433, 2, 29431))
    if second:
        warehouses.append(CJWarehouseStock(VID, '8', 'Second Warehouse', origin, 3, 3, 0))
    obs = CJStockObservation(VID, at, tuple(warehouses))
    stock = review_cj_stock(obs, CJStockReviewPolicy(destination, (origin,)), now_utc=NOW)
    route = evaluate_shipping(obs, sku=SKU, origin=origin, destination=destination,
        raw_methods=[{'logisticsName': 'USPS+'}] if names else [], now_utc=NOW)
    if not names:
        status = CJLinkedStatus.NO_ROUTE_NO_TARGET
    elif managed:
        status = CJLinkedStatus.CJ_MANAGED_REVIEW_ONLY
    elif factory:
        status = CJLinkedStatus.FACTORY_ONLY_NO_TARGET
    else:
        status = CJLinkedStatus.NO_REPORTED_STOCK_NO_TARGET
    return CJLinkedTestReport(status, 'a'*64, 80, '1403920038016192512', VID, SKU,
        'gid://shopify/Shop/102740558196', 'gid://shopify/ProductVariant/57233707925876',
        'gid://shopify/InventoryItem/58136544903540', origin, destination, stock, route)


def plan(r=None, *, area='2', cap=5, now=NOW):
    return rehearse_inventory(report() if r is None else r, area_id=area, max_lab_units=cap, now_utc=now)


def test_live_hoodie_scenario_capped():
    p = plan()
    assert p.status is RehearsalStatus.LAB_REHEARSAL_ONLY
    assert (p.cj_managed_observed, p.review_quantity, p.hypothetical_draft_quantity) == (25, 23, 5)
    assert p.shopify_target_quantity is None and p.shopify_write_authorized is False
    assert p.inventory_authority_verified is p.supplier_source_timestamp_verified is p.fulfillment_guaranteed is False
    assert p.vid == VID and p.sku == SKU and p.area_id == '2'


def test_factory_only_cap():
    p = plan(report(0, 29390, origin='CN', destination='CO', area='1'), area='1')
    assert p.status is RehearsalStatus.LINK_NOT_ELIGIBLE
    assert p.hypothetical_draft_quantity is None


@pytest.mark.parametrize('managed, expected', [(1,None),(2,None),(3,1),(5,3),(7,5),(10000,5)])
def test_buffer_and_cap(managed, expected):
    assert plan(report(managed, 29431)).hypothetical_draft_quantity == expected


@pytest.mark.parametrize('cap', [0,6,-1,True,1.5,'5',None])
def test_invalid_caps(cap):
    with pytest.raises(PlanError): plan(cap=cap)


@pytest.mark.parametrize('area', ['', 'US', '2/1', '9'*13, 2, None])
def test_invalid_area(area):
    with pytest.raises(PlanError): plan(area=area)


def test_wrong_area():
    assert plan(area='1').status is RehearsalStatus.WAREHOUSE_NOT_UNAMBIGUOUS


def test_ambiguous_origin():
    assert plan(report(second=True)).status is RehearsalStatus.WAREHOUSE_NOT_UNAMBIGUOUS


def test_no_shipping():
    assert plan(report(names=False)).hypothetical_draft_quantity is None


@pytest.mark.parametrize('delta', [timedelta(minutes=2, seconds=1), timedelta(seconds=-31)])
def test_retrieval_age(delta):
    assert plan(now=NOW+delta).status is RehearsalStatus.RETRIEVAL_NOT_FRESH


@pytest.mark.parametrize('changes', [{'mapping_active':True},{'shopify_write_authorized':True},
    {'shopify_target_quantity':0},{'inventory_authority_verified':True},
    {'supplier_source_timestamp_verified':True},{'fulfillment_guaranteed':True},
    {'stored_evidence_sha256':'bad'},{'sku':'wrong'},{'origin':'CN'}])
def test_inconsistent_reports_rejected(changes):
    with pytest.raises(PlanError): plan(replace(report(), **changes))


def test_inconsistent_quantities_rejected():
    r=report()
    with pytest.raises(PlanError): plan(replace(r, shipping=replace(r.shipping, cj_managed_units=999)))


def test_tampered_preview_rejected():
    r=report()
    rows=(replace(r.stock.warehouses[0], preview_cj_only=25), *r.stock.warehouses[1:])
    with pytest.raises(PlanError): plan(replace(r, stock=replace(r.stock, warehouses=rows)))


def test_lower_operator_cap():
    assert plan(cap=1).hypothetical_draft_quantity == 1


ARGS=['--vid',VID,'--origin','US','--destination','US','--area','2','--max-test-units','5']


def test_cli_requires_read(monkeypatch, capsys):
    monkeypatch.setattr(app,'load_linked_report',lambda **kw: pytest.fail('must not read'))
    assert app.main(ARGS)==0
    assert 'NOT RUN' in capsys.readouterr().out


def test_cli_bad_cap_before_network(monkeypatch):
    monkeypatch.setattr(app,'load_linked_report',lambda **kw: pytest.fail('must not read'))
    assert app.main(ARGS[:-1]+['6','--read'])==2


def test_cli_rejects_execute():
    with pytest.raises(SystemExit): app.main(ARGS+['--read','--execute'])


def test_cli_output(monkeypatch, capsys):
    # Use the actual clock for this CLI smoke test, not a fixed environment date.
    r=report()
    def load(**kw):
        assert kw == {'vid':VID,'origin':'US','destination':'US'}
        return replace(r, stock=replace(r.stock,captured_at_utc=datetime.now(timezone.utc)))
    monkeypatch.setattr(app,'load_linked_report',load)
    assert app.main(ARGS+['--read'])==0
    out=capsys.readouterr().out
    assert 'HYPOTHETICAL DRAFT QUANTITY: 5' in out
    assert 'SHOPIFY TARGET GENERATED: False' in out
    assert 'SHOPIFY WRITE AUTHORIZED: False' in out


def test_cli_exception_sanitized(monkeypatch, capsys):
    def fail(**kw): raise RuntimeError('SECRET_TEST_TOKEN')
    monkeypatch.setattr(app,'load_linked_report',fail)
    assert app.main(ARGS+['--read'])==2
    assert 'SECRET_TEST_TOKEN' not in capsys.readouterr().out
