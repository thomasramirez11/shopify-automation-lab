"""V3A synthetic discovery, policy, and boundary regression tests."""
from dataclasses import FrozenInstanceError
import socket

import pytest

from fulfillment.eligibility import evaluate_order
from fulfillment.models import DiscoveryError, DecisionCode
from fulfillment.routing import LocalRoute, RoutingPolicy
from scripts.fulfillment_demo import (
    DOMAIN, SHOP, ORDER, LOCATION, LOCAL_VARIANT, LOCAL_ITEM, SUPPLIER_VARIANT,
    SyntheticTransport, synthetic_routing, group, connection, main, synthetic_id,
)
from shopify.fulfillment_readonly import ShopifyFulfillmentReader
from shopify.queries.fulfillment_readonly import IDENTITY_QUERY, ORDER_GATE_QUERY, ORDER_QUERY, GROUP_LIMIT, LINE_LIMIT


@pytest.fixture
def fake():
    return SyntheticTransport()


def reader(fake):
    return ShopifyFulfillmentReader(fake, expected_shop_id=SHOP, expected_domain=DOMAIN)


def order(fake):
    return fake.responses[ORDER_QUERY]["order"]


def groups(fake):
    return order(fake)["fulfillmentOrders"]["nodes"]


def first_line(fake):
    return groups(fake)[0]["lineItems"]["nodes"][0]


def decision(fake, routing=None):
    return evaluate_order(reader(fake).discover(ORDER), routing or synthetic_routing())[0]


def test_mixed_order_is_classified_per_group(fake):
    observed = reader(fake).discover(ORDER)
    decisions = evaluate_order(observed, synthetic_routing())
    assert [d.code for d in decisions] == [DecisionCode.LOCAL_REVIEW_CANDIDATE, DecisionCode.BLOCKED]
    assert [d.remaining_units for d in decisions] == [2, 1]
    assert all(not d.execution_authorized for d in decisions)
    assert observed.coverage == "VISIBLE_SCOPE_ONLY"
    assert fake.calls == [(IDENTITY_QUERY, None), (ORDER_GATE_QUERY, {"id": ORDER}),
                          (ORDER_QUERY, {"id": ORDER, "groups": GROUP_LIMIT, "lines": LINE_LIMIT})]
    with pytest.raises(FrozenInstanceError):
        observed.test = False
    assert evaluate_order(observed, synthetic_routing()) == decisions


@pytest.mark.parametrize("value", [None, "", "gid://shopify/Product/102", "gid://shopify/Order/0", "gid://shopify/Order/102\n", True])
def test_invalid_order_identity_never_reads(fake, value):
    with pytest.raises(DiscoveryError):
        reader(fake).discover(value)
    assert fake.calls == []


@pytest.mark.parametrize("attribute,value", [("store_domain", "wrong.myshopify.com"), ("api_version", "2026-10")])
def test_transport_pinning(fake, attribute, value):
    setattr(fake, attribute, value)
    with pytest.raises(DiscoveryError):
        reader(fake)
    assert not fake.calls


@pytest.mark.parametrize("field,value", [("id", "gid://shopify/Shop/999"), ("myshopifyDomain", "wrong.myshopify.com")])
def test_wrong_shop_stops_before_order_read(fake, field, value):
    fake.responses[IDENTITY_QUERY]["shop"][field] = value
    with pytest.raises(DiscoveryError, match="identity mismatch"):
        reader(fake).discover(ORDER)
    assert len(fake.calls) == 1


@pytest.mark.parametrize("handles", [[], ["read_orders"], ["read_orders", "write_merchant_managed_fulfillment_orders"],
    ["read_orders", "read_merchant_managed_fulfillment_orders", "read_products"],
    ["read_orders", "read_merchant_managed_fulfillment_orders", "read_locations"]])
def test_missing_explicit_read_scopes(fake, handles):
    fake.responses[IDENTITY_QUERY]["currentAppInstallation"]["accessScopes"] = [{"handle": h} for h in handles]
    with pytest.raises(DiscoveryError, match="read scopes"):
        reader(fake).discover(ORDER)
    assert len(fake.calls) == 1


@pytest.mark.parametrize("field,value", [("test", False), ("test", 1), ("id", "gid://shopify/Order/999")])
def test_order_gate_stops_before_details(fake, field, value):
    fake.responses[ORDER_GATE_QUERY]["order"][field] = value
    with pytest.raises(DiscoveryError):
        reader(fake).discover(ORDER)
    assert len(fake.calls) == 2


def test_test_flag_changes(fake):
    order(fake)["test"] = False
    with pytest.raises(DiscoveryError, match="changed"):
        reader(fake).discover(ORDER)


@pytest.mark.parametrize("which", ["groups", "lines"])
def test_truncated_connections_fail_closed(fake, which):
    target = order(fake)["fulfillmentOrders"] if which == "groups" else groups(fake)[0]["lineItems"]
    target["pageInfo"]["hasNextPage"] = True
    with pytest.raises(DiscoveryError, match="page limit"):
        reader(fake).discover(ORDER)


@pytest.mark.parametrize("value", [None, "false", 0])
def test_invalid_page_flag(fake, value):
    order(fake)["fulfillmentOrders"]["pageInfo"]["hasNextPage"] = value
    with pytest.raises(DiscoveryError):
        reader(fake).discover(ORDER)


@pytest.mark.parametrize("field,value", [("remainingQuantity", -1), ("remainingQuantity", 6),
    ("remainingQuantity", True), ("totalQuantity", "5"), ("requiresShipping", "true"),
    ("id", "gid://shopify/LineItem/2"), ("inventoryItemId", "gid://shopify/ProductVariant/2")])
def test_bad_line_fields(fake, field, value):
    first_line(fake)[field] = value
    with pytest.raises(DiscoveryError):
        reader(fake).discover(ORDER)


@pytest.mark.parametrize("which", ["group", "line"])
def test_duplicate_resource_identity(fake, which):
    if which == "group":
        groups(fake)[1]["id"] = groups(fake)[0]["id"]
    else:
        groups(fake)[1]["lineItems"]["nodes"][0]["id"] = first_line(fake)["id"]
    with pytest.raises(DiscoveryError, match="Duplicate"):
        reader(fake).discover(ORDER)


def test_split_order_line_id_is_not_duplicate_fulfillment_line(fake):
    groups(fake)[1]["lineItems"]["nodes"][0]["lineItem"]["id"] = first_line(fake)["lineItem"]["id"]
    assert len(reader(fake).discover(ORDER).fulfillment_orders) == 2


@pytest.mark.parametrize("field,value,expected", [("cancelledAt", "2026-01-01T01:00:00Z", DecisionCode.BLOCKED),
    ("displayFinancialStatus", "PENDING", DecisionCode.MANUAL_REVIEW),
    ("displayFinancialStatus", "PARTIALLY_REFUNDED", DecisionCode.MANUAL_REVIEW),
    ("displayFinancialStatus", None, DecisionCode.MANUAL_REVIEW),
    ("fullyPaid", False, DecisionCode.MANUAL_REVIEW)])
def test_order_policy(fake, field, value, expected):
    order(fake)[field] = value
    assert decision(fake).code == expected


@pytest.mark.parametrize("field,value,expected", [("status", "ON_HOLD", DecisionCode.BLOCKED),
    ("status", "SCHEDULED", DecisionCode.DEFERRED), ("status", "CLOSED", DecisionCode.MANUAL_REVIEW),
    ("status", "IN_PROGRESS", DecisionCode.MANUAL_REVIEW), ("status", "FUTURE_STATUS", DecisionCode.MANUAL_REVIEW),
    ("requestStatus", "SUBMITTED", DecisionCode.MANUAL_REVIEW),
    ("fulfillmentHolds", [{"reason": "OTHER"}], DecisionCode.BLOCKED),
    ("supportedActions", [], DecisionCode.MANUAL_REVIEW),
    ("deliveryMethod", None, DecisionCode.MANUAL_REVIEW),
    ("deliveryMethod", {"methodType": "PICK_UP"}, DecisionCode.MANUAL_REVIEW),
    ("assignedLocation", {"location": None}, DecisionCode.MANUAL_REVIEW)])
def test_group_policy(fake, field, value, expected):
    groups(fake)[0][field] = value
    assert decision(fake).code == expected


def test_zero_remaining_no_action(fake):
    first_line(fake)["remainingQuantity"] = 0
    assert decision(fake).code == DecisionCode.NO_ACTION


def test_digital_not_candidate(fake):
    first_line(fake)["requiresShipping"] = False
    assert decision(fake).code == DecisionCode.MANUAL_REVIEW


def test_unknown_item_not_candidate(fake):
    first_line(fake)["inventoryItemId"] = None
    assert decision(fake).code == DecisionCode.MANUAL_REVIEW


def test_deleted_variant_not_candidate(fake):
    first_line(fake)["lineItem"]["variant"] = None
    assert decision(fake).code == DecisionCode.MANUAL_REVIEW


def test_default_routing_has_no_authority(fake):
    assert decision(fake, RoutingPolicy()).code == DecisionCode.MANUAL_REVIEW


def test_supplier_mixed_with_local_blocks_entire_group(fake):
    groups(fake)[0]["lineItems"]["nodes"] += group(303, supplier=True)["lineItems"]["nodes"]
    assert decision(fake).code == DecisionCode.BLOCKED
    assert decision(fake).remaining_units == 3


def test_empty_visible_groups_are_not_proof_of_no_work(fake):
    order(fake)["fulfillmentOrders"] = connection([])
    assert decision(fake).code == DecisionCode.INCOMPLETE_DISCOVERY


def test_empty_visible_lines_incomplete(fake):
    groups(fake)[0]["lineItems"] = connection([])
    assert decision(fake).code == DecisionCode.INCOMPLETE_DISCOVERY


def test_oversized_response_rejected(fake):
    order(fake)["fulfillmentOrders"]["nodes"] = [group(300+i) for i in range(GROUP_LIMIT+1)]
    with pytest.raises(DiscoveryError, match="oversized"):
        reader(fake).discover(ORDER)


def test_missing_nullable_field_is_not_null(fake):
    del order(fake)["cancelledAt"]
    with pytest.raises(DiscoveryError, match="Missing"):
        reader(fake).discover(ORDER)


def test_transport_error_sanitized(fake, monkeypatch):
    def fail(*args):
        raise RuntimeError("PRIVATE_SENTINEL")
    monkeypatch.setattr(fake, "graphql", fail)
    with pytest.raises(DiscoveryError, match="^Shopify read unavailable\\.$") as exc:
        reader(fake).discover(ORDER)
    assert exc.value.__suppress_context__


def test_route_configuration_conflicts():
    local = LocalRoute(LOCATION, LOCAL_VARIANT, LOCAL_ITEM)
    with pytest.raises(ValueError):
        RoutingPolicy((local, local))
    with pytest.raises(ValueError):
        RoutingPolicy((local,), (LOCAL_VARIANT,))


def test_no_customer_fields_or_mutations():
    for query in (IDENTITY_QUERY, ORDER_GATE_QUERY, ORDER_QUERY):
        assert query.lstrip().startswith("query ")
        assert not any(field in query.lower() for field in ("mutation", "customer", "address", "email", "phone", "destination", "firstname", "lastname"))


def test_demo_no_network_or_database(monkeypatch, capsys, tmp_path):
    import sqlite3
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected external or SQLite operation")
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.chdir(tmp_path)
    assert main() == 0
    output = capsys.readouterr().out
    assert "LOCAL_REVIEW_CANDIDATE | REMAINING: 2" in output
    assert "BLOCKED | REMAINING: 1" in output
    assert "REAL API CALLS: 0 | SQLITE WRITES: 0" in output
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("field,value", [("isActive", False), ("isFulfillmentService", True)])
def test_local_route_requires_active_merchant_location(fake, field, value):
    groups(fake)[0]["assignedLocation"]["location"][field] = value
    assert decision(fake).reasons == ("MERCHANT_LOCATION_NOT_CONFIRMED",)

def test_inventory_scope_alternative(fake):
    fake.responses[IDENTITY_QUERY]["currentAppInstallation"]["accessScopes"][-1]["handle"] = "read_inventory"
    assert decision(fake).code == DecisionCode.LOCAL_REVIEW_CANDIDATE
