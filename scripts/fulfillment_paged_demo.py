"""Synthetic-only demonstration of both nested pagination dimensions."""
from copy import deepcopy

from fulfillment.eligibility import evaluate_order
from scripts.fulfillment_demo import DOMAIN, SHOP, ORDER, SyntheticTransport, group, synthetic_id, synthetic_routing
from shopify.fulfillment_paged import PagedShopifyFulfillmentReader
from shopify.queries.fulfillment_paged import ORDER_GROUP_PAGE, GROUP_LINE_PAGE, ORDER_RECHECK

STAMP = "2026-12-01T00:00:00Z"


def page(nodes, cursor, more=False):
    return {"nodes": nodes, "pageInfo": {"hasNextPage": more, "endCursor": cursor}}


class PagedSyntheticTransport(SyntheticTransport):
    def __init__(self):
        super().__init__()
        self.header = {"id": ORDER, "test": True, "cancelledAt": None,
                       "displayFinancialStatus": "PAID", "fullyPaid": True, "updatedAt": STAMP}
        local, supplier = group(201), group(202, supplier=True)
        first_line = local.pop("lineItems")["nodes"][0]
        second_line = deepcopy(first_line)
        second_line.update(id=synthetic_id("FulfillmentOrderLineItem", 299), remainingQuantity=1)
        second_line["lineItem"]["id"] = synthetic_id("LineItem", 399)
        supplier_line = supplier.pop("lineItems")["nodes"][0]
        for entry in (local, supplier):
            entry.update(orderId=ORDER, updatedAt=STAMP)
        self.group_pages = {None: page([local], "group-1", True),
                            "group-1": page([supplier], "group-2")}
        self.line_pages = {
            (local["id"], None): {**local, "lineItems": page([first_line], "line-1", True)},
            (local["id"], "line-1"): {**local, "lineItems": page([second_line], "line-2")},
            (supplier["id"], None): {**supplier, "lineItems": page([supplier_line], "supplier-1")},
        }

    def graphql(self, query, variables=None):
        if query not in (ORDER_GROUP_PAGE, GROUP_LINE_PAGE, ORDER_RECHECK):
            return super().graphql(query, variables)
        self.calls.append((query, deepcopy(variables)))
        if query == ORDER_GROUP_PAGE:
            result = {"order": {**self.header, "fulfillmentOrders": self.group_pages[variables["after"]]}}
        elif query == GROUP_LINE_PAGE:
            result = {"fulfillmentOrder": self.line_pages[(variables["id"], variables["after"])]}
        else:
            result = {"order": self.header}
        return deepcopy(result)


def main():
    transport = PagedSyntheticTransport()
    reader = PagedShopifyFulfillmentReader(transport, expected_shop_id=SHOP, expected_domain=DOMAIN)
    observation = reader.discover(ORDER)
    print("V3A.1 OFFLINE PAGINATION DEMO")
    print("COVERAGE:", observation.coverage)
    print("VISIBLE GROUPS:", len(observation.fulfillment_orders))
    print("VISIBLE LINES:", sum(len(g.lines) for g in observation.fulfillment_orders))
    for decision in evaluate_order(observation, synthetic_routing()):
        print(decision.code.value, "| REMAINING:", decision.remaining_units)
    print("FAKE READS:", len(transport.calls))
    print("EXECUTION AUTHORIZED: False")
    print("REAL API CALLS: 0 | SQLITE WRITES: 0")


if __name__ == "__main__":
    main()
