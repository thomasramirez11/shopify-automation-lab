"""Restricted read adapter over the accepted ShopifyClient.graphql contract.

Only an explicitly selected test order is read. No configuration imports,
local persistence, customer fields, CJ dependency or mutation methods.
"""
from datetime import datetime, timezone
import re
from typing import Protocol

from fulfillment.models import DiscoveryError, FulfillmentLine, FulfillmentOrder, OrderObservation, gid
from shopify.queries.fulfillment_readonly import (
    IDENTITY_QUERY, ORDER_GATE_QUERY, ORDER_QUERY, GROUP_LIMIT, LINE_LIMIT,
)


class QueryTransport(Protocol):
    store_domain: str
    api_version: str

    def graphql(self, query: str, variables: dict | None = None) -> dict: ...


def _obj(value):
    if not isinstance(value, dict):
        raise DiscoveryError("Missing or invalid response object.")
    return value


def _list(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise DiscoveryError("Missing or oversized response list.")
    return value


def _bool(value):
    if type(value) is not bool:
        raise DiscoveryError("Missing or invalid boolean field.")
    return value


def _enum(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", value):
        raise DiscoveryError("Missing or invalid status field.")
    return value


def _quantity(value):
    if type(value) is not int or not 0 <= value <= 2_147_483_647:
        raise DiscoveryError("Missing or invalid quantity.")
    return value


def _nullable(obj, key):
    if key not in obj:
        raise DiscoveryError("Missing required response field.")
    return obj[key]


def _optional_gid(value, resource):
    return None if value is None else gid(value, resource)


def _nodes(connection, limit):
    connection = _obj(connection)
    if _bool(_obj(connection.get("pageInfo")).get("hasNextPage")):
        raise DiscoveryError("Incomplete discovery: page limit exceeded.")
    return _list(connection.get("nodes"), limit)


def _unique(values):
    if len(values) != len(set(values)):
        raise DiscoveryError("Duplicate resource identity in discovery.")


def _line(raw):
    row = _obj(raw)
    order_line = _obj(row.get("lineItem"))
    variant = _nullable(order_line, "variant")
    total = _quantity(row.get("totalQuantity"))
    remaining = _quantity(row.get("remainingQuantity"))
    if remaining > total:
        raise DiscoveryError("Remaining quantity exceeds total quantity.")
    return FulfillmentLine(
        gid(row.get("id"), "FulfillmentOrderLineItem"),
        gid(order_line.get("id"), "LineItem"),
        None if variant is None else gid(_obj(variant).get("id"), "ProductVariant"),
        _optional_gid(_nullable(row, "inventoryItemId"), "InventoryItem"),
        total, remaining, _bool(row.get("requiresShipping")),
    )


def _group(raw):
    row = _obj(raw)
    location = _nullable(_obj(row.get("assignedLocation")), "location")
    merchant_location_active = False
    if location is not None:
        location = _obj(location)
        active = _bool(location.get("isActive"))
        service = _bool(location.get("isFulfillmentService"))
        merchant_location_active = active and not service
    method = _nullable(row, "deliveryMethod")
    holds = _list(row.get("fulfillmentHolds"), 100)
    for hold in holds:
        _enum(_obj(hold).get("reason"))
    actions = tuple(_enum(_obj(a).get("action")) for a in _list(row.get("supportedActions"), 100))
    _unique(actions)
    lines = tuple(_line(line) for line in _nodes(row.get("lineItems"), LINE_LIMIT))
    return FulfillmentOrder(
        gid(row.get("id"), "FulfillmentOrder"),
        None if location is None else gid(location.get("id"), "Location"),
        merchant_location_active,
        _enum(row.get("status")), _enum(row.get("requestStatus")), actions,
        bool(holds), None if method is None else _enum(_obj(method).get("methodType")), lines,
    )


class ShopifyFulfillmentReader:
    """Fixed-query capability, not a sandbox or authorization firewall."""

    def __init__(self, transport: QueryTransport, *, expected_shop_id: str, expected_domain: str):
        self._transport = transport
        self._shop_id = gid(expected_shop_id, "Shop")
        if not isinstance(expected_domain, str) or not re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.myshopify\.com", expected_domain
        ):
            raise DiscoveryError("Invalid expected Shopify domain.")
        self._domain = expected_domain
        self._check_transport()

    def _check_transport(self):
        if self._transport.store_domain != self._domain or self._transport.api_version != "2026-07":
            raise DiscoveryError("Unexpected Shopify transport identity or API version.")

    def _read(self, query, variables=None):
        self._check_transport()
        try:
            data = self._transport.graphql(query, variables)
        except Exception:
            raise DiscoveryError("Shopify read unavailable.") from None
        self._check_transport()
        return _obj(data)

    def _verify_identity(self):
        data = self._read(IDENTITY_QUERY)
        shop = _obj(data.get("shop"))
        if shop.get("id") != self._shop_id or shop.get("myshopifyDomain") != self._domain:
            raise DiscoveryError("Shopify identity mismatch.")
        scopes = _list(_obj(data.get("currentAppInstallation")).get("accessScopes"), 1000)
        handles = set()
        for entry in scopes:
            handle = _obj(entry).get("handle")
            if not isinstance(handle, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,99}", handle):
                raise DiscoveryError("Invalid access scope response.")
            handles.add(handle)
        if (not {"read_orders", "read_merchant_managed_fulfillment_orders", "read_products"} <= handles
                or not {"read_locations", "read_inventory"} & handles):
            raise DiscoveryError("Required read scopes not explicitly confirmed.")

    def discover(self, order_id: str) -> OrderObservation:
        order_id = gid(order_id, "Order")
        self._verify_identity()
        gate = _obj(self._read(ORDER_GATE_QUERY, {"id": order_id}).get("order"))
        if gate.get("id") != order_id or not _bool(gate.get("test")):
            raise DiscoveryError("Selected order is not a verified test order.")
        row = _obj(self._read(ORDER_QUERY, {"id": order_id, "groups": GROUP_LIMIT, "lines": LINE_LIMIT}).get("order"))
        if row.get("id") != order_id or not _bool(row.get("test")):
            raise DiscoveryError("Order identity or test flag changed.")
        cancelled = _nullable(row, "cancelledAt")
        if cancelled is not None:
            try:
                if not isinstance(cancelled, str) or len(cancelled) > 40 or datetime.fromisoformat(cancelled).utcoffset() is None:
                    raise ValueError
            except ValueError:
                raise DiscoveryError("Invalid cancellation timestamp.") from None
        financial = _nullable(row, "displayFinancialStatus")
        groups = tuple(_group(group) for group in _nodes(row.get("fulfillmentOrders"), GROUP_LIMIT))
        _unique([g.id for g in groups])
        _unique([line.id for group in groups for line in group.lines])
        return OrderObservation(self._shop_id, order_id, datetime.now(timezone.utc).isoformat(), True,
                                cancelled is not None, None if financial is None else _enum(financial),
                                _bool(row.get("fullyPaid")), groups)
