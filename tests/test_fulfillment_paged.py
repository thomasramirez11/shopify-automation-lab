"""Synthetic-only pagination, drift and safety boundary checks."""
from copy import deepcopy
import socket

import pytest

from fulfillment.eligibility import evaluate_order
from fulfillment.models import DiscoveryError, DecisionCode
from scripts.fulfillment_demo import DOMAIN, SHOP, ORDER, synthetic_routing, synthetic_id
from scripts.fulfillment_paged_demo import PagedSyntheticTransport, page, main
from shopify.fulfillment_paged import PagedShopifyFulfillmentReader, _pages
from shopify.queries.fulfillment_readonly import IDENTITY_QUERY, ORDER_GATE_QUERY
from shopify.queries.fulfillment_paged import ORDER_GROUP_PAGE, GROUP_LINE_PAGE, ORDER_RECHECK


@pytest.fixture
def fake():
    return PagedSyntheticTransport()


def discover(fake):
    return PagedShopifyFulfillmentReader(fake, expected_shop_id=SHOP, expected_domain=DOMAIN).discover(ORDER)


def local_first(fake):
    return fake.line_pages[(synthetic_id("FulfillmentOrder", 201), None)]


def local_second(fake):
    return fake.line_pages[(synthetic_id("FulfillmentOrder", 201), "line-1")]


def test_mixed_paged_order(fake):
    observation = discover(fake)
    decisions = evaluate_order(observation, synthetic_routing())
    assert observation.coverage == "VISIBLE_SCOPE_ONLY"
    assert [len(g.lines) for g in observation.fulfillment_orders] == [2, 1]
    assert [d.code for d in decisions] == [DecisionCode.LOCAL_REVIEW_CANDIDATE, DecisionCode.BLOCKED]
    assert [d.remaining_units for d in decisions] == [3, 1]
    assert all(not d.execution_authorized for d in decisions)
    assert [q for q, _ in fake.calls] == [IDENTITY_QUERY, ORDER_GATE_QUERY, ORDER_GROUP_PAGE,
        ORDER_GROUP_PAGE, GROUP_LINE_PAGE, GROUP_LINE_PAGE, GROUP_LINE_PAGE, ORDER_RECHECK, IDENTITY_QUERY]
    assert [v["after"] for q, v in fake.calls if q == ORDER_GROUP_PAGE] == [None, "group-1"]
    assert [v["after"] for q, v in fake.calls if q == GROUP_LINE_PAGE] == [None, "line-1", None]


@pytest.mark.parametrize("cursor", [None, "", "x\n", " ", 1, "a"*4097])
def test_invalid_cursor(fake, cursor):
    fake.group_pages[None]["pageInfo"]["endCursor"] = cursor
    with pytest.raises(DiscoveryError, match="cursor"):
        discover(fake)
    assert len(fake.calls) == 3


@pytest.mark.parametrize("dimension", ["group", "line"])
def test_repeated_cursor(fake, dimension):
    target = fake.group_pages["group-1"] if dimension == "group" else local_second(fake)["lineItems"]
    target["pageInfo"]["endCursor"] = "group-1" if dimension == "group" else "line-1"
    with pytest.raises(DiscoveryError, match="cursor"):
        discover(fake)


@pytest.mark.parametrize("dimension", ["group", "line"])
def test_duplicate_resource(fake, dimension):
    if dimension == "group":
        fake.group_pages["group-1"]["nodes"] = deepcopy(fake.group_pages[None]["nodes"])
    else:
        local_second(fake)["lineItems"]["nodes"] = deepcopy(local_first(fake)["lineItems"]["nodes"])
    with pytest.raises(DiscoveryError, match="Duplicate"):
        discover(fake)


def test_duplicate_line_across_groups(fake):
    fake.line_pages[(synthetic_id("FulfillmentOrder", 202), None)]["lineItems"]["nodes"][0]["id"] = local_first(fake)["lineItems"]["nodes"][0]["id"]
    with pytest.raises(DiscoveryError, match="Duplicate"):
        discover(fake)


@pytest.mark.parametrize("dimension", ["group", "line"])
def test_budget_exhaustion(dimension):
    calls = []
    def fetch(cursor):
        calls.append(cursor)
        return page([{"id": len(calls)}], str(len(calls)), True)
    with pytest.raises(DiscoveryError, match="budget"):
        _pages(fetch, page_size=5 if dimension == "group" else 20, max_pages=3)
    assert calls == [None, "1", "2"]


@pytest.mark.parametrize("bad", [None, {}, {"nodes": [], "pageInfo": {"hasNextPage": 1, "endCursor": None}},
    page([], "x", True), page([], "x"), page([1, 2], "x")])
def test_malformed_page(bad):
    with pytest.raises(DiscoveryError):
        _pages(lambda _: bad, page_size=1, max_pages=3)


def test_empty_continuation():
    with pytest.raises(DiscoveryError, match="empty page"):
        _pages(lambda cursor: page([1], "x", True) if cursor is None else page([], None), page_size=1, max_pages=3)


def test_empty_initial_connection(fake):
    fake.group_pages[None] = page([], None)
    observation = discover(fake)
    assert not observation.fulfillment_orders
    assert evaluate_order(observation, synthetic_routing())[0].code == DecisionCode.INCOMPLETE_DISCOVERY


@pytest.mark.parametrize("field,value", [("id", synthetic_id("FulfillmentOrder", 999)),
    ("orderId", synthetic_id("Order", 999)), ("status", "CLOSED"), ("requestStatus", "SUBMITTED"),
    ("updatedAt", "2026-12-02T00:00:00Z"), ("supportedActions", []), ("fulfillmentHolds", [{"reason": "OTHER"}])])
def test_group_drift(fake, field, value):
    local_second(fake)[field] = value
    with pytest.raises(DiscoveryError, match="changed|different order"):
        discover(fake)


@pytest.mark.parametrize("field,value", [("test", False), ("fullyPaid", False),
    ("displayFinancialStatus", "REFUNDED"), ("cancelledAt", "2026-12-02T00:00:00Z"),
    ("updatedAt", "2026-12-02T00:00:00Z")])
@pytest.mark.parametrize("query", [ORDER_GROUP_PAGE, ORDER_RECHECK])
def test_order_drift(fake, field, value, query):
    original = fake.graphql
    def changed(q, variables=None):
        result = original(q, variables)
        if q == query and (q == ORDER_RECHECK or variables["after"] is not None):
            result["order"][field] = value
        return result
    fake.graphql = changed
    with pytest.raises(DiscoveryError, match="changed"):
        discover(fake)


@pytest.mark.parametrize("value", [None, "bad", "2026-12-01", "2026-12-01T00:00:00", 1])
def test_invalid_timestamp(fake, value):
    fake.header["updatedAt"] = value
    with pytest.raises(DiscoveryError, match="timestamp"):
        discover(fake)


def test_initial_gate_blocks_non_test(fake):
    fake.responses[ORDER_GATE_QUERY]["order"]["test"] = False
    with pytest.raises(DiscoveryError, match="test order"):
        discover(fake)
    assert len(fake.calls) == 2


def test_final_scope_check(fake):
    original = fake.graphql
    def changed(q, variables=None):
        result = original(q, variables)
        if q == IDENTITY_QUERY and len(fake.calls) > 1:
            result["currentAppInstallation"]["accessScopes"] = []
        return result
    fake.graphql = changed
    with pytest.raises(DiscoveryError, match="read scopes"):
        discover(fake)


def test_sanitized_transport_error(fake):
    original = fake.graphql
    def changed(q, variables=None):
        if q == GROUP_LINE_PAGE:
            raise RuntimeError("PRIVATE-EXAMPLE")
        return original(q, variables)
    fake.graphql = changed
    with pytest.raises(DiscoveryError) as exc:
        discover(fake)
    assert str(exc.value) == "Shopify read unavailable."


def test_invalid_remaining_quantity(fake):
    local_second(fake)["lineItems"]["nodes"][0]["remainingQuantity"] = 999
    with pytest.raises(DiscoveryError, match="exceeds"):
        discover(fake)


def test_demo_no_network(monkeypatch, capsys):
    def blocked(*args, **kwargs):
        raise AssertionError("Network prohibited")
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    main()
    output = capsys.readouterr().out
    assert "VISIBLE GROUPS: 2" in output and "VISIBLE LINES: 3" in output
    assert "FAKE READS: 9" in output and "EXECUTION AUTHORIZED: False" in output
    assert "REAL API CALLS: 0 | SQLITE WRITES: 0" in output
