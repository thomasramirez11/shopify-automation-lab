"""Entirely offline V3A demonstration. No real client, configuration or database."""
from copy import deepcopy

from fulfillment.eligibility import evaluate_order
from fulfillment.routing import LocalRoute, RoutingPolicy
from shopify.fulfillment_readonly import ShopifyFulfillmentReader
from shopify.queries.fulfillment_readonly import IDENTITY_QUERY, ORDER_GATE_QUERY, ORDER_QUERY


def synthetic_id(resource, number):
    return f"gid://shopify/{resource}/{number}"


DOMAIN = "synthetic-example.myshopify.com"
SHOP = synthetic_id("Shop", 101)
ORDER = synthetic_id("Order", 102)
LOCATION = synthetic_id("Location", 103)
LOCAL_VARIANT = synthetic_id("ProductVariant", 104)
LOCAL_ITEM = synthetic_id("InventoryItem", 105)
SUPPLIER_VARIANT = synthetic_id("ProductVariant", 106)


def connection(nodes):
    return {"nodes": nodes, "pageInfo": {"hasNextPage": False}}


def group(number, *, supplier=False):
    return {
        "id": synthetic_id("FulfillmentOrder", number), "status": "OPEN",
        "requestStatus": "UNSUBMITTED", "assignedLocation": {"location": {"id": LOCATION, "isActive": True, "isFulfillmentService": False}},
        "supportedActions": [{"action": "CREATE_FULFILLMENT"}], "fulfillmentHolds": [],
        "deliveryMethod": {"methodType": "SHIPPING"}, "lineItems": connection([{
            "id": synthetic_id("FulfillmentOrderLineItem", number + 20),
            "lineItem": {"id": synthetic_id("LineItem", number + 40),
                         "variant": {"id": SUPPLIER_VARIANT if supplier else LOCAL_VARIANT}},
            "inventoryItemId": synthetic_id("InventoryItem", 107) if supplier else LOCAL_ITEM,
            "totalQuantity": 5, "remainingQuantity": 1 if supplier else 2,
            "requiresShipping": True,
        }]),
    }


class SyntheticTransport:
    store_domain = DOMAIN
    api_version = "2026-07"

    def __init__(self):
        self.calls = []
        self.responses = {
            IDENTITY_QUERY: {"shop": {"id": SHOP, "myshopifyDomain": DOMAIN},
                             "currentAppInstallation": {"accessScopes": [
                                 {"handle": "read_orders"}, {"handle": "read_merchant_managed_fulfillment_orders"},
                                 {"handle": "read_products"}, {"handle": "read_locations"}]}},
            ORDER_GATE_QUERY: {"order": {"id": ORDER, "test": True}},
            ORDER_QUERY: {"order": {"id": ORDER, "test": True, "cancelledAt": None,
                                   "displayFinancialStatus": "PAID", "fullyPaid": True,
                                   "fulfillmentOrders": connection([group(201), group(202, supplier=True)])}},
        }

    def graphql(self, query, variables=None):
        self.calls.append((query, deepcopy(variables)))
        return deepcopy(self.responses[query])


def synthetic_routing():
    return RoutingPolicy((LocalRoute(LOCATION, LOCAL_VARIANT, LOCAL_ITEM),), (SUPPLIER_VARIANT,))


def main():
    transport = SyntheticTransport()
    observed = ShopifyFulfillmentReader(transport, expected_shop_id=SHOP, expected_domain=DOMAIN).discover(ORDER)
    print("V3A OFFLINE SYNTHETIC DEMO")
    print("COVERAGE:", observed.coverage)
    for decision in evaluate_order(observed, synthetic_routing()):
        print(decision.code.value, "| REMAINING:", decision.remaining_units,
              "| REASON:", ", ".join(decision.reasons))
    print("FAKE READS:", len(transport.calls))
    print("EXECUTION AUTHORIZED: False")
    print("REAL API CALLS: 0 | SQLITE WRITES: 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
