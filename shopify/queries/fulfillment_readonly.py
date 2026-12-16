"""Fixed Shopify Admin GraphQL 2026-07 queries. No customer fields."""
IDENTITY_QUERY = """
query V3FulfillmentIdentity {
  shop { id myshopifyDomain }
  currentAppInstallation { accessScopes { handle } }
}
"""
ORDER_GATE_QUERY = """
query V3FulfillmentOrderGate($id: ID!) {
  order(id: $id) { id test }
}
"""
# Bound the initial nested read. A truncated connection is a hard error,
# never silently treated as complete. Larger orders require a later extension.
GROUP_LIMIT = 10
LINE_LIMIT = 20
ORDER_QUERY = """
query V3FulfillmentOrder($id: ID!, $groups: Int!, $lines: Int!) {
  order(id: $id) {
    id test cancelledAt displayFinancialStatus fullyPaid
    fulfillmentOrders(first: $groups, displayable: false) {
      pageInfo { hasNextPage }
      nodes {
        id status requestStatus
        assignedLocation { location { id isActive isFulfillmentService } }
        supportedActions { action }
        fulfillmentHolds { reason }
        deliveryMethod { methodType }
        lineItems(first: $lines) {
          pageInfo { hasNextPage }
          nodes {
            id totalQuantity remainingQuantity requiresShipping inventoryItemId
            lineItem { id variant { id } }
          }
        }
      }
    }
  }
}
"""
