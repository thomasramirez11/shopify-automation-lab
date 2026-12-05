"""V2.8D/11: bounded, supplier-only discovery using zero real provider calls."""
from __future__ import annotations

import io
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from supplier.adapters.cj_auth import CJAuthError
from supplier.adapters.cj_catalog import (
    CJProduct, CJVariant, CJWarehouseStock, CJStockObservation,
    CJCatalogService, CJCatalogError, CJDiscoveryVariants,
)
from supplier.lifecycle.cj_managed_discovery import (
    CJDiscoveryError, DiscoveryStatus, discover_managed_candidates,
)
from scripts.cj_managed_stock_discovery_readonly import main

NOW = datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc)
P1 = CJProduct("CJ-PID-001", "CJ-SPU-001", "Baseball cap")
P2 = CJProduct("CJ-PID-002", "CJ-SPU-002", "Training shirt")
V11 = CJVariant(P1.pid, "CJ-VID-011", "CJ-SKU-011", "Cap Cyan")
V12 = CJVariant(P1.pid, "CJ-VID-012", "CJ-SKU-012", "Cap Blue")
V21 = CJVariant(P2.pid, "CJ-VID-021", "CJ-SKU-021", "Shirt L")
V22 = CJVariant(P2.pid, "CJ-VID-022", "CJ-SKU-022", "Shirt M")


def wh(vid: str, country="CN", managed=0, factory=50, area="1"):
    return CJWarehouseStock(vid, area, f"{country} Warehouse", country,
                            managed + factory, managed, factory)


class FakeCatalog:
    def __init__(self, *, products=None, variants=None, stock=None):
        self.products = [P1, P2] if products is None else products
        self.variant_rows = {P1.pid: [V11, V12], P2.pid: [V21, V22]} if variants is None else variants
        self.stock_rows = {V11.vid: [wh(V11.vid, managed=0)],
                           V12.vid: [wh(V12.vid, managed=12, factory=3)],
                           V21.vid: [wh(V21.vid, "US", managed=40)],
                           V22.vid: [wh(V22.vid, managed=2)]} if stock is None else stock
        self.calls = []

    def search(self, term, *, limit):
        self.calls.append(("search", term, limit))
        return tuple(self.products[:limit])

    def variants_for_discovery(self, pid):
        self.calls.append(("variants", pid))
        return CJDiscoveryVariants(tuple(self.variant_rows[pid]), 0)

    def stock(self, vid):
        self.calls.append(("stock", vid))
        rows = self.stock_rows[vid]
        if isinstance(rows, CJStockObservation):
            return rows
        return CJStockObservation(vid, NOW, tuple(rows))


def discover(fake=None, **overrides):
    kw = dict(search="baseball cap", origin_country="CN",
              max_products=2, max_variants_per_product=2,
              max_stock_reads=4)
    kw.update(overrides)
    return discover_managed_candidates(fake or FakeCatalog(), **kw)


def run_cli(args):
    out = io.StringIO()
    with redirect_stdout(out):
        result = main(args)
    return result, out.getvalue()


def test_01_managed_candidate_only_cj_stock_not_factory():
    r = discover()
    assert r.status == DiscoveryStatus.CJ_MANAGED_CANDIDATES_OBSERVED
    assert [x.vid for x in r.candidates] == [V12.vid, V22.vid]
    assert [x.cj_managed_units for x in r.candidates] == [12, 2]
    assert r.candidates[0].factory_units == 3
    assert r.candidates[0].observed_at_utc == NOW


def test_02_factory_only_is_safely_excluded():
    f = FakeCatalog(stock={V11.vid: [wh(V11.vid, managed=0, factory=29390)]},
                    variants={P1.pid: [V11]}, products=[P1])
    r = discover(f)
    assert r.status == DiscoveryStatus.NO_CJ_MANAGED_CANDIDATES_IN_SAMPLE
    assert r.candidates == () and r.stock_reads == 1


def test_03_us_origin_finds_us_managed_stock_not_cn():
    r = discover(origin_country="US")
    assert [x.vid for x in r.candidates] == [V21.vid]
    assert r.candidates[0].origin_country == "US"


def test_04_zero_products_never_requests_variants_or_stock():
    f = FakeCatalog(products=[])
    r = discover(f)
    assert r.status == DiscoveryStatus.NO_CJ_MANAGED_CANDIDATES_IN_SAMPLE
    assert r.products_found == 0 and r.stock_reads == 0
    assert f.calls == [("search", "baseball cap", 2)]


def test_05_product_and_variant_counts_bound_request_budget():
    f = FakeCatalog()
    r = discover(f, max_products=2, max_variants_per_product=2, max_stock_reads=3)
    assert r.stock_reads == 3 and r.products_examined == 2
    assert len([x for x in f.calls if x[0] == "stock"]) == 3
    assert r.api_points_upper_estimate == 100  # 50 search + 2 x 10 variants + 3 x 10 stock


def test_06_one_product_one_variant_single_stock_read():
    f = FakeCatalog()
    r = discover(f, max_products=1, max_variants_per_product=1, max_stock_reads=1)
    assert r.variants_examined == 1 and r.stock_reads == 1
    assert r.products_examined == 1 and r.products_found == 1
    assert r.api_points_upper_estimate == 70


def test_07_max_possible_requests_are_bounded_by_validation():
    f = FakeCatalog(products=[P1, P2, CJProduct("CJ-PID-003", "CJ-SPU-003", "Hoodie")],
                    variants={P1.pid:[V11,V12], P2.pid:[V21,V22], "CJ-PID-003":[]})
    r = discover(f, max_products=3, max_stock_reads=6)
    assert r.stock_reads == 4 and r.products_examined == 3
    assert r.api_points_upper_estimate == 120


def test_08_can_report_multiple_warehouses_for_one_variant():
    f = FakeCatalog(products=[P1], variants={P1.pid:[V11]},
                    stock={V11.vid:[wh(V11.vid, managed=5, area="1"),
                                      wh(V11.vid, managed=7, area="2")]})
    r = discover(f)
    assert [(x.area_id, x.cj_managed_units) for x in r.candidates] == [("1", 5), ("2", 7)]


def test_09_report_never_authorizes_any_shopify_action_even_if_positive():
    r = discover()
    assert r.candidates
    assert not r.supplier_timestamp_verified
    assert not r.shipping_verified
    assert not r.shopify_mapping_verified
    assert not r.inventory_source_of_truth_verified
    assert not r.shopify_target_generated
    assert not r.shopify_write_authorized


@pytest.mark.parametrize("bad", ["", "x", " base", "base ", "a" * 81, "line\nbreak", 7])
def test_10_invalid_search_blocks_before_network(bad):
    f = FakeCatalog()
    with pytest.raises(CJDiscoveryError):
        discover(f, search=bad)
    assert f.calls == []


@pytest.mark.parametrize("bad", ["", "cn", "USA", "C1", "C/", None])
def test_11_invalid_country_blocks_before_network(bad):
    f = FakeCatalog()
    with pytest.raises(CJDiscoveryError):
        discover(f, origin_country=bad)
    assert f.calls == []


@pytest.mark.parametrize("field,bad", [
    ("max_products", 0), ("max_products", 4),
    ("max_products", True), ("max_products", "3"),
    ("max_variants_per_product", 0), ("max_variants_per_product", 3),
    ("max_stock_reads", 0), ("max_stock_reads", 7),
])
def test_12_bad_request_limits_block_before_network(field, bad):
    f = FakeCatalog()
    with pytest.raises(CJDiscoveryError):
        discover(f, **{field: bad})
    assert f.calls == []


def test_13_product_response_exceeding_limit_is_rejected():
    class Oversized(FakeCatalog):
        def search(self, term, *, limit):
            self.calls.append(("search", term, limit))
            return tuple([P1, P2, P1, P2])
    with pytest.raises(CJDiscoveryError, match="exceeded"):
        discover(Oversized(), max_products=2)


def test_14_wrong_variant_parent_is_rejected():
    wrong = CJVariant("CJ-PID-WRONG", V11.vid, V11.sku, V11.name)
    f = FakeCatalog(products=[P1], variants={P1.pid:[wrong]})
    with pytest.raises(CJDiscoveryError, match="parent"):
        discover(f)
    assert all(x[0] != "stock" for x in f.calls)


def test_15_duplicate_supplier_variant_id_is_rejected():
    f = FakeCatalog(products=[P1], variants={P1.pid:[V11,V11]})
    with pytest.raises(CJDiscoveryError, match="Duplicate"):
        discover(f)


def test_16_duplicate_sku_distinct_vid_is_rejected():
    second = CJVariant(P1.pid, V12.vid, V11.sku, V12.name)
    f = FakeCatalog(products=[P1], variants={P1.pid:[V11,second]})
    with pytest.raises(CJDiscoveryError, match="Duplicate"):
        discover(f)


def test_17_wrong_stock_vid_is_rejected():
    fake = FakeCatalog(products=[P1], variants={P1.pid:[V11]}, stock={
        V11.vid: CJStockObservation("CJ-VID-WRONG", NOW, (wh(V11.vid),)),
    })
    with pytest.raises(CJDiscoveryError, match="stock response"):
        discover(fake)


def test_18_wrong_warehouse_vid_is_rejected():
    fake = FakeCatalog(products=[P1], variants={P1.pid:[V11]}, stock={
        V11.vid: CJStockObservation(V11.vid, NOW, (wh("CJ-VID-WRONG", managed=1),)),
    })
    with pytest.raises(CJDiscoveryError, match="warehouse row"):
        discover(fake)


def test_19_cli_no_read_does_not_initialize_client():
    with patch("scripts.cj_managed_stock_discovery_readonly.CJAuthClient", side_effect=AssertionError("network")):
        rc, out = run_cli([])
    assert rc == 0 and "NOT_RUN" in out and "SHOPIFY" in out


def test_20_cli_invalid_precheck_does_not_initialize_client():
    with patch("scripts.cj_managed_stock_discovery_readonly.CJAuthClient", side_effect=AssertionError("network")):
        rc, out = run_cli(["--max-stock-reads", "99", "--read"])
    assert rc == 2 and "BLOCKED" in out


def test_21_cli_positive_candidate_does_not_enable_write():
    from contextlib import nullcontext
    f = FakeCatalog()
    with patch("scripts.cj_managed_stock_discovery_readonly.load_dotenv") as dot, \
         patch("scripts.cj_managed_stock_discovery_readonly.CJAuthClient", return_value=nullcontext(object())), \
         patch("scripts.cj_managed_stock_discovery_readonly.CJCatalogService", return_value=f):
        rc, out = run_cli(["--search", "baseball cap", "--read"])
    assert rc == 0 and "CJ_MANAGED_CANDIDATES_OBSERVED" in out
    assert "CJ-SKU-012" in out
    assert "SHOPIFY TARGET GENERATED: False" in out and "SHOPIFY WRITE AUTHORIZED: False" in out
    dot.assert_called_once()


def test_22_cli_factory_only_is_green_review_not_error():
    from contextlib import nullcontext
    f = FakeCatalog(products=[P1], variants={P1.pid:[V11]}, stock={V11.vid:[wh(V11.vid, managed=0, factory=29390)]})
    with patch("scripts.cj_managed_stock_discovery_readonly.load_dotenv"), \
         patch("scripts.cj_managed_stock_discovery_readonly.CJAuthClient", return_value=nullcontext(object())), \
         patch("scripts.cj_managed_stock_discovery_readonly.CJCatalogService", return_value=f):
        rc, out = run_cli(["--read"])
    assert rc == 0 and "NO_CJ_MANAGED_CANDIDATES_IN_SAMPLE" in out
    assert "CJ-MANAGED WAREHOUSE CANDIDATES: 0" in out


def test_23_cli_auth_failure_redacts_secrets():
    with patch("scripts.cj_managed_stock_discovery_readonly.load_dotenv"), \
         patch("scripts.cj_managed_stock_discovery_readonly.CJAuthClient", side_effect=CJAuthError("CJ HTTP request was rejected (or redirected).")):
        rc, out = run_cli(["--read"])
    assert rc == 2 and "STATUS: BLOCKED" in out
    assert "CJ HTTP request was rejected" in out
    assert "CJ_API_KEY=" not in out


def test_24_cli_invalid_origin_is_rejected_pre_network():
    with patch("scripts.cj_managed_stock_discovery_readonly.CJAuthClient", side_effect=AssertionError("network")):
        rc, out = run_cli(["--origin", "China", "--read"])
    assert rc == 2 and "STATUS: BLOCKED" in out and "Origin" in out


# V2.8D/11A: reproduce the real provider validation failure through the adapter.
def raw_variant(vid=V11.vid, sku=V11.sku, pid=P1.pid):
    return {"pid": pid, "vid": vid, "variantSku": sku, "variantNameEn": "Cap"}


class RawCJ:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def catalog_get(self, endpoint, params):
        self.calls.append((endpoint, params))
        if endpoint.endswith("/listV2"):
            return {"content": [{"productList": [{"id": P1.pid, "spu": P1.spu, "nameEn": P1.name}]}]}
        if endpoint.endswith("/variant/query"):
            return self.rows
        if endpoint.endswith("/stock/queryByVid"):
            return [{"vid": params["vid"], "areaId": 1, "areaEn": "China Warehouse",
                     "countryCode": "CN", "totalInventoryNum": 15,
                     "cjInventoryNum": 12, "factoryInventoryNum": 3}]
        raise AssertionError("unexpected request")


@pytest.mark.parametrize("bad", [None, "", "   ", "a", "SKU with spaces", "x" * 201, 123, "BAD\x1bSKU"])
def test_11a_invalid_sku_is_skipped_only_for_discovery(bad):
    rows = [raw_variant(sku=bad), raw_variant(vid=V12.vid, sku=V12.sku)]
    raw = RawCJ(rows)
    catalog = CJCatalogService(raw, now=lambda: NOW)
    with pytest.raises(CJCatalogError, match="variant SKU"):
        catalog.variants(P1.pid)
    raw.calls.clear()
    report = discover(catalog, max_variants_per_product=1)
    assert report.invalid_sku_rows_skipped == 1
    assert [c.vid for c in report.candidates] == [V12.vid]
    assert report.stock_reads == 1 and report.api_points_upper_estimate == 70
    assert [p for e, p in raw.calls if e.endswith("/stock/queryByVid")] == [{"vid": V12.vid}]
    assert report.shopify_write_authorized is False


def test_11a_all_invalid_skus_are_not_stock_candidates():
    raw = RawCJ([raw_variant(sku=None), raw_variant(vid=V12.vid, sku="")])
    report = discover(CJCatalogService(raw, now=lambda: NOW))
    assert report.invalid_sku_rows_skipped == 2
    assert report.stock_reads == 0 and report.variants_examined == 0
    assert report.status == DiscoveryStatus.NO_CJ_MANAGED_CANDIDATES_IN_SAMPLE
    assert report.api_points_upper_estimate == 60


@pytest.mark.parametrize("rows", [
    [raw_variant(sku=None, pid="WRONG-PID")],
    [raw_variant(sku=None, vid="")],
    [raw_variant(sku=None), raw_variant(sku=V12.sku)],
    [None],
])
def test_11a_structural_and_identity_errors_remain_blocking(rows):
    raw = RawCJ(rows)
    with pytest.raises(CJCatalogError):
        discover(CJCatalogService(raw, now=lambda: NOW))
    assert not any(e.endswith("/stock/queryByVid") for e, p in raw.calls)


def test_11a_cli_reports_skip_count_without_raw_bad_sku():
    from contextlib import nullcontext
    raw = RawCJ([raw_variant(sku="INVALID SKU SECRET-LIKE"), raw_variant(vid=V12.vid, sku=V12.sku)])
    with patch("scripts.cj_managed_stock_discovery_readonly.load_dotenv"), \
         patch("scripts.cj_managed_stock_discovery_readonly.CJAuthClient", return_value=nullcontext(raw)):
        rc, out = run_cli(["--read"])
    assert rc == 0 and "INVALID SKU ROWS SKIPPED (all returned rows): 1" in out
    assert "INVALID SKU SECRET-LIKE" not in out
    assert "SHOPIFY WRITE AUTHORIZED: False" in out
