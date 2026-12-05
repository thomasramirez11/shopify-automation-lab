"""V2.8D/4: provider-fake acceptance; zero external network and writes."""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import requests

from supplier.adapters.cj_auth import CJAuthClient, CJAuthError, CJ_ORIGIN
from supplier.adapters.cj_catalog import CJCatalogService, CJCatalogError
from scripts.cj_catalog_readonly import main

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=timezone.utc)
KEY = "FAKE-KEY-NEVER-REAL"
ACCESS = "FAKE-ACCESS-NOT-REAL"


def reply(data):
    return {"code": 200, "result": True, "success": True, "data": data}


def tokens():
    return reply({"accessToken": ACCESS, "refreshToken": "FAKE-REFRESH",
                  "accessTokenExpiryDate": (NOW + timedelta(days=1)).isoformat(),
                  "refreshTokenExpiryDate": (NOW + timedelta(days=2)).isoformat()})


def products():
    return reply({"content": [{"productList": [{"id": "CJ-PID-001", "spu": "CJ-SPU-001",
                                                 "nameEn": "Athletic training shirt"},
                                                {"id": "CJ-PID-002", "spu": "CJ-SPU-002",
                                                 "nameEn": "Fitness cap"}]}],
                  "pageNumber": 1})


def variants():
    return reply([{"pid": "CJ-PID-001", "vid": "CJ-VID-001", "variantSku": "CJ-TSHIRT-L",
                   "variantNameEn": "Training shirt Black L"}])


def warehouses():
    return reply([{"vid": "CJ-VID-001", "areaId": "1", "areaEn": "China Warehouse",
                   "countryCode": "CN", "totalInventoryNum": 58,
                   "cjInventoryNum": 48, "factoryInventoryNum": 10},
                  {"vid": "CJ-VID-001", "areaId": 2, "areaEn": "US Warehouse",
                   "countryCode": "US", "totalInventoryNum": 15,
                   "cjInventoryNum": 15, "factoryInventoryNum": 0}])


class FakeResponse:
    def __init__(self, data, *, status=200, content_type="application/json"):
        self.raw = json.dumps(data).encode("utf-8")
        self.headers = {"Content-Type": content_type}
        self.status_code = status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_content(self, chunk_size=16384):
        for index in range(0, len(self.raw), chunk_size):
            yield self.raw[index:index + chunk_size]


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        if not self.responses:
            raise AssertionError("Unexpected network call")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def service(data, *, timestamp=lambda: NOW):
    fake = FakeSession([FakeResponse(tokens()), FakeResponse(data)])
    cj = CJAuthClient(api_key=KEY, session=fake, utc_now=lambda: NOW,
                      min_request_interval=0)
    return CJCatalogService(cj, now=timestamp), fake


def test_01_search_reads_nested_content_without_stock_assumptions():
    svc, fake = service(products())
    result = svc.search("training", limit=2)
    assert len(result) == 2 and result[0].spu == "CJ-SPU-001"
    method, url, kw = fake.calls[-1]
    assert method == "GET" and url == CJ_ORIGIN + "/api2.0/v1/product/listV2"
    assert kw["params"] == {"keyWord": "training", "page": 1, "size": 2}
    assert kw["headers"]["CJ-Access-Token"] == ACCESS
    assert kw["verify"] is True and kw["allow_redirects"] is False
    assert kw["stream"] is True


def test_02_variants_use_exact_product_id_and_supplier_sku():
    svc, fake = service(variants())
    result = svc.variants("CJ-PID-001")
    assert result[0].vid == "CJ-VID-001" and result[0].sku == "CJ-TSHIRT-L"
    assert fake.calls[-1][2]["params"] == {"pid": "CJ-PID-001"}


def test_03_warehouse_stock_preserves_warehouse_and_factory_distinction():
    svc, fake = service(warehouses())
    result = svc.stock("CJ-VID-001")
    assert len(result.warehouses) == 2
    assert result.warehouses[0].cj_managed_inventory == 48
    assert result.warehouses[0].factory_inventory == 10
    assert result.warehouses[1].country == "US"
    assert result.observed_at_utc == NOW
    assert fake.calls[-1][2]["params"] == {"vid": "CJ-VID-001"}


def test_04_no_products_is_not_a_fake_result():
    svc, _ = service(reply({"content": []}))
    assert svc.search("noresults") == ()


def test_05_zero_warehouses_is_valid_non_authoritative_observation():
    svc, _ = service(reply([]))
    assert svc.stock("CJ-VID-001").warehouses == ()


def test_06_catalog_transport_blocks_any_arbitrary_endpoint():
    cj = CJAuthClient(api_key=KEY, session=FakeSession([]))
    with pytest.raises(CJAuthError, match="not allowed"):
        cj.catalog_get("/api2.0/v1/shopping/order/create", {"pid": "foo"})


def test_07_post_stock_api_is_forbidden():
    cj = CJAuthClient(api_key=KEY, session=FakeSession([]))
    with pytest.raises(CJAuthError):
        cj._request("POST", "/api2.0/v1/product/stock/queryByVid", payload={"vid": "CJ-VID-001"})


def test_08_catalog_get_requires_exact_keys_and_auth():
    cj = CJAuthClient(api_key=KEY, session=FakeSession([]))
    with pytest.raises(CJAuthError):
        cj.catalog_get("/api2.0/v1/product/listV2", {"keyWord": "shirt"})
    with pytest.raises(CJAuthError):
        cj._request("GET", "/api2.0/v1/product/stock/queryByVid", params={"vid": "CJ-VID-001"})


def test_09_invalid_empty_term_blocked_before_network():
    svc, fake = service(products())
    with pytest.raises(CJCatalogError):
        svc.search(" ")
    assert not fake.calls


def test_10_invalid_search_limit_blocked():
    svc, fake = service(products())
    for limit in (0, 6, True, "5"):
        with pytest.raises(CJCatalogError):
            svc.search("shirt", limit=limit)
    assert not fake.calls


def test_11_invalid_pid_prevented():
    svc, fake = service(variants())
    with pytest.raises(CJCatalogError):
        svc.variants("../secret")
    assert not fake.calls


def test_12_invalid_vid_prevented():
    svc, fake = service(warehouses())
    with pytest.raises(CJCatalogError):
        svc.stock("evil?&pid=123")
    assert not fake.calls


def test_13_bad_product_shape_blocked():
    svc, _ = service(reply({"content": {}}))
    with pytest.raises(CJCatalogError, match="structure"):
        svc.search("shirt")


def test_14_missing_spu_blocked():
    r = products(); del r["data"]["content"][0]["productList"][0]["spu"]
    with pytest.raises(CJCatalogError):
        service(r)[0].search("shirt")


def test_15_duplicate_products_are_deduplicated():
    r = products()
    r["data"]["content"][0]["productList"].append(r["data"]["content"][0]["productList"][0])
    assert len(service(r)[0].search("shirt", limit=5)) == 2


def test_16_wrong_variant_parent_rejected():
    r = variants(); r["data"][0]["pid"] = "WRONG"
    with pytest.raises(CJCatalogError, match="parent"):
        service(r)[0].variants("CJ-PID-001")


def test_17_duplicate_variant_ids_rejected():
    r = variants(); r["data"].append(r["data"][0])
    with pytest.raises(CJCatalogError, match="uniqueness"):
        service(r)[0].variants("CJ-PID-001")


def test_18_wrong_stock_vid_rejected():
    r = warehouses(); r["data"][0]["vid"] = "WRONG-VID"
    with pytest.raises(CJCatalogError, match="wrong variant"):
        service(r)[0].stock("CJ-VID-001")


def test_19_duplicate_warehouse_rejected():
    r = warehouses(); r["data"].append(r["data"][0])
    with pytest.raises(CJCatalogError, match="duplicate"):
        service(r)[0].stock("CJ-VID-001")


def test_20_negative_inventory_rejected():
    r = warehouses(); r["data"][0]["totalInventoryNum"] = -1
    with pytest.raises(CJCatalogError, match="total stock"):
        service(r)[0].stock("CJ-VID-001")


def test_21_bool_instead_of_integer_rejected():
    r = warehouses(); r["data"][0]["cjInventoryNum"] = True
    with pytest.raises(CJCatalogError):
        service(r)[0].stock("CJ-VID-001")


def test_22_wrong_stock_shape_rejected():
    with pytest.raises(CJAuthError, match="structure"):
        service(reply({"inventories": []}))[0].stock("CJ-VID-001")


def test_23_provider_error_is_sanitized():
    raw = {"code": 1602001, "result": False, "message": "SECRET-DO-NOT-PRINT", "data": None}
    with pytest.raises(CJAuthError) as exc:
        service(raw)[0].stock("CJ-VID-001")
    assert "1602001" in str(exc.value) and "SECRET" not in str(exc.value)


def test_24_transport_exception_redacted():
    fake = FakeSession([FakeResponse(tokens()), requests.ConnectionError("SECRET-SHOULD-NOT-PRINT")])
    cj = CJAuthClient(api_key=KEY, session=fake, utc_now=lambda: NOW, min_request_interval=0)
    with pytest.raises(CJAuthError) as exc:
        CJCatalogService(cj).stock("CJ-VID-001")
    assert "SECRET" not in str(exc.value)


def test_25_cli_no_read_means_no_credentials_or_http(monkeypatch):
    monkeypatch.delenv("CJ_API_KEY", raising=False)
    output = io.StringIO()
    with redirect_stdout(output):
        assert main(["--search", "shirt"]) == 0
    assert "NOT RUN" in output.getvalue()


def test_26_cli_stock_reports_no_auto_shopify_write(monkeypatch):
    monkeypatch.setenv("CJ_API_KEY", KEY)
    fake = FakeSession([FakeResponse(tokens()), FakeResponse(warehouses())])
    original = CJAuthClient
    class FixedClient(original):
        def __init__(self, *, api_key):
            super().__init__(api_key=api_key, session=fake, utc_now=lambda: NOW,
                             min_request_interval=0)
    output = io.StringIO()
    with patch("scripts.cj_catalog_readonly.CJAuthClient", FixedClient):
        with redirect_stdout(output):
            assert main(["--stock", "CJ-VID-001", "--read"]) == 0
    text = output.getvalue()
    assert "CJ_WAREHOUSE_STOCK_READ_ONLY" in text
    assert "SHOPIFY INVENTORY UPDATE AUTHORIZED: False" in text
    assert "factory=10" in text and KEY not in text and ACCESS not in text


def test_27_cli_blocks_user_invalid_input_without_secret(monkeypatch):
    monkeypatch.setenv("CJ_API_KEY", KEY)
    output = io.StringIO()
    with redirect_stdout(output):
        assert main(["--stock", "bad?vid=secret", "--read"]) == 2
    assert "BLOCKED" in output.getvalue() and KEY not in output.getvalue()


def test_28_malformed_remote_name_cannot_insert_control_chars():
    r = products(); r["data"]["content"][0]["productList"][0]["nameEn"] = "Shirt\x1b[31m hacked\n"
    obj = service(r)[0].search("shirt")[0]
    assert "\x1b" not in obj.name and "\n" not in obj.name


def test_29_utc_retrieval_time_is_not_supplier_source_timestamp():
    t = datetime(2026, 11, 27, 8, 30, tzinfo=timezone(timedelta(hours=-5)))
    obj = service(warehouses(), timestamp=lambda: t)[0].stock("CJ-VID-001")
    assert obj.observed_at_utc.hour == 13 and obj.observed_at_utc.utcoffset().total_seconds() == 0


def test_30_catalog_query_does_not_add_generic_post_permission():
    cj = CJAuthClient(api_key=KEY, session=FakeSession([]))
    with pytest.raises(CJAuthError):
        cj._request("POST", "/api2.0/v1/product/listV2",
                    payload={"keyWord": "shirt"}, access_token=ACCESS)
