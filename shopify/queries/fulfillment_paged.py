"""Fixed, address-free Shopify Admin GraphQL 2026-07 read operations."""

GROUP_PAGE_SIZE = 5
LINE_PAGE_SIZE = 20
MAX_GROUP_PAGES = 3
MAX_LINE_PAGES = 3

ORDER_FIELDS = "id test cancelledAt displayFinancialStatus fullyPaid updatedAt"
GROUP_FIELDS = """
    id orderId updatedAt status requestStatus
    assignedLocation { location { id isActive isFulfillmentService } }
    supportedActions { action }
    fulfillmentHolds { reason }
    deliveryMethod { methodType }
"""
LINE_FIELDS = """
    id totalQuantity remainingQuantity requiresShipping inventoryItemId
    lineItem { id variant { id } }
"""
ORDER_GROUP_PAGE = """
query V3FulfillmentGroupPage($id: ID!, $first: Int!, $after: String) {
  order(id: $id) {
    %s
    fulfillmentOrders(first: $first, after: $after, displayable: false) {
      pageInfo { hasNextPage endCursor }
      nodes { %s }
    }
  }
}
""" % (ORDER_FIELDS, GROUP_FIELDS)
GROUP_LINE_PAGE = """
query V3FulfillmentLinePage($id: ID!, $first: Int!, $after: String) {
  fulfillmentOrder(id: $id) {
    %s
    lineItems(first: $first, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { %s }
    }
  }
}
""" % (GROUP_FIELDS, LINE_FIELDS)
ORDER_RECHECK = """
query V3FulfillmentOrderRecheck($id: ID!) {
  order(id: $id) { %s }
}
""" % ORDER_FIELDS
