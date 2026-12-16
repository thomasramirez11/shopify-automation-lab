"""Bounded visible-scope discovery; no live entrypoint or dispatch authority.

Reuse the accepted adapter's parsing and identity checks. These private helpers
are intentionally shared within the Shopify adapter layer; regression tests pin
that dependency. A successful observation is not an atomic snapshot.
"""
from dataclasses import replace
from datetime import datetime, timezone

from fulfillment.models import DiscoveryError, OrderObservation, gid
from shopify.fulfillment_readonly import (
    ShopifyFulfillmentReader, _obj, _list, _bool, _enum, _nullable, _unique, _group, _line,
)
from shopify.queries.fulfillment_readonly import ORDER_GATE_QUERY
from shopify.queries.fulfillment_paged import (
    ORDER_GROUP_PAGE, GROUP_LINE_PAGE, ORDER_RECHECK,
    GROUP_PAGE_SIZE, LINE_PAGE_SIZE, MAX_GROUP_PAGES, MAX_LINE_PAGES,
)


def _timestamp(value):
    try:
        if not isinstance(value, str) or len(value) > 40:
            raise ValueError
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise DiscoveryError("Invalid observation timestamp.") from None


def _header(row, order_id):
    row = _obj(row)
    if row.get("id") != order_id or not _bool(row.get("test")):
        raise DiscoveryError("Order identity or test flag changed.")
    cancelled = _nullable(row, "cancelledAt")
    financial = _nullable(row, "displayFinancialStatus")
    return (None if cancelled is None else _timestamp(cancelled),
            None if financial is None else _enum(financial),
            _bool(row.get("fullyPaid")), _timestamp(row.get("updatedAt")))


def _group_header(row, order_id):
    row = _obj(row)
    if row.get("orderId") != order_id:
        raise DiscoveryError("Fulfillment group belongs to a different order.")
    # Reuse the existing validated group metadata parser without passing a
    # fabricated completed observation to the policy: lines are filled below.
    metadata = _group({**row, "lineItems": {"nodes": [], "pageInfo": {"hasNextPage": False}}})
    return metadata, _timestamp(row.get("updatedAt"))


def _pages(fetch, *, page_size, max_pages):
    """Collect a bounded connection, rejecting incomplete or cyclic cursors."""
    cursor = None
    seen = set()
    result = []
    for _ in range(max_pages):
        connection = _obj(fetch(cursor))
        nodes = _list(connection.get("nodes"), page_size)
        info = _obj(connection.get("pageInfo"))
        more = _bool(info.get("hasNextPage"))
        end = _nullable(info, "endCursor")
        if not nodes:
            if more or cursor is not None or end is not None:
                raise DiscoveryError("Incomplete or inconsistent empty page.")
            return result
        if (not isinstance(end, str) or not 0 < len(end) <= 4096
                or any(not 33 <= ord(c) <= 126 for c in end) or end in seen):
            raise DiscoveryError("Invalid or repeated pagination cursor.")
        seen.add(end)
        result.extend(nodes)
        if not more:
            return result
        cursor = end
    raise DiscoveryError("Incomplete discovery: pagination budget exceeded.")


class PagedShopifyFulfillmentReader(ShopifyFulfillmentReader):
    """Additive reader; old V3A reader remains unchanged and callable."""

    def discover(self, order_id: str) -> OrderObservation:
        order_id = gid(order_id, "Order")
        self._verify_identity()
        gate = _obj(self._read(ORDER_GATE_QUERY, {"id": order_id}).get("order"))
        if gate.get("id") != order_id or not _bool(gate.get("test")):
            raise DiscoveryError("Selected order is not a verified test order.")
        first_header = None

        def fetch_groups(cursor):
            nonlocal first_header
            row = _obj(self._read(ORDER_GROUP_PAGE, {
                "id": order_id, "first": GROUP_PAGE_SIZE, "after": cursor,
            }).get("order"))
            header = _header(row, order_id)
            if first_header is None:
                first_header = header
            elif header != first_header:
                raise DiscoveryError("Order changed during discovery.")
            return row.get("fulfillmentOrders")

        raw_groups = _pages(fetch_groups, page_size=GROUP_PAGE_SIZE, max_pages=MAX_GROUP_PAGES)
        headers = [_group_header(raw, order_id) for raw in raw_groups]
        _unique([metadata.id for metadata, _ in headers])
        groups = []
        for metadata, updated in headers:
            def fetch_lines(cursor):
                row = _obj(self._read(GROUP_LINE_PAGE, {
                    "id": metadata.id, "first": LINE_PAGE_SIZE, "after": cursor,
                }).get("fulfillmentOrder"))
                if _group_header(row, order_id) != (metadata, updated):
                    raise DiscoveryError("Fulfillment group changed during discovery.")
                return row.get("lineItems")

            lines = tuple(_line(raw) for raw in _pages(
                fetch_lines, page_size=LINE_PAGE_SIZE, max_pages=MAX_LINE_PAGES,
            ))
            groups.append(replace(metadata, lines=lines))
        _unique([line.id for group in groups for line in group.lines])
        final = self._read(ORDER_RECHECK, {"id": order_id}).get("order")
        if _header(final, order_id) != first_header:
            raise DiscoveryError("Order changed during discovery.")
        self._verify_identity()
        cancelled, financial, paid, _ = first_header
        return OrderObservation(self._shop_id, order_id, datetime.now(timezone.utc).isoformat(),
                                True, cancelled is not None, financial, paid, tuple(groups))
