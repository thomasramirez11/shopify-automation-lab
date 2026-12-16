"""Deterministic review-only policy for already validated observations."""
from fulfillment.models import Decision, DecisionCode, FulfillmentOrder, OrderObservation
from fulfillment.routing import Route, RoutingPolicy


def evaluate_order(observation: OrderObservation, routing: RoutingPolicy) -> tuple[Decision, ...]:
    if not observation.fulfillment_orders:
        return (Decision(None, DecisionCode.INCOMPLETE_DISCOVERY,
                         ("NO_VISIBLE_FULFILLMENT_ORDERS",), 0),)
    return tuple(_evaluate_group(observation, group, routing) for group in observation.fulfillment_orders)


def _evaluate_group(order: OrderObservation, group: FulfillmentOrder, routing: RoutingPolicy) -> Decision:
    outstanding = tuple(line for line in group.lines if line.remaining > 0)
    remaining = sum(line.remaining for line in outstanding)

    def result(code: DecisionCode, *reasons: str) -> Decision:
        return Decision(group.id, code, reasons, remaining)

    # Explicit blocks take precedence over ordinary no-action states.
    if not order.test:
        return result(DecisionCode.BLOCKED, "NOT_TEST_ORDER")
    if order.cancelled:
        return result(DecisionCode.BLOCKED, "ORDER_CANCELLED")
    if group.has_holds or group.status == "ON_HOLD":
        return result(DecisionCode.BLOCKED, "FULFILLMENT_HOLD")
    if not group.lines:
        return result(DecisionCode.INCOMPLETE_DISCOVERY, "NO_VISIBLE_LINE_ITEMS")
    if not outstanding:
        return result(DecisionCode.NO_ACTION, "NO_REMAINING_UNITS")
    routes = tuple(routing.classify(group.location_id, line) for line in outstanding)
    if Route.SUPPLIER_BLOCKED in routes:
        return result(DecisionCode.BLOCKED, "SUPPLIER_ROUTE_DISABLED")
    if order.financial_status != "PAID" or not order.fully_paid:
        return result(DecisionCode.MANUAL_REVIEW, "PAYMENT_REVIEW_REQUIRED")
    if group.request_status != "UNSUBMITTED":
        return result(DecisionCode.MANUAL_REVIEW, "REQUEST_STATUS_REVIEW_REQUIRED")
    if group.status == "SCHEDULED":
        return result(DecisionCode.DEFERRED, "SCHEDULED")
    if group.status != "OPEN":
        return result(DecisionCode.MANUAL_REVIEW, "FULFILLMENT_STATUS_REVIEW_REQUIRED")
    if group.delivery_method != "SHIPPING" or any(not line.requires_shipping for line in outstanding):
        return result(DecisionCode.MANUAL_REVIEW, "DELIVERY_METHOD_REVIEW_REQUIRED")
    if "CREATE_FULFILLMENT" not in group.actions:
        return result(DecisionCode.MANUAL_REVIEW, "REQUIRED_ACTION_UNAVAILABLE")
    if not group.merchant_location_active:
        return result(DecisionCode.MANUAL_REVIEW, "MERCHANT_LOCATION_NOT_CONFIRMED")
    if any(route != Route.LOCAL for route in routes):
        return result(DecisionCode.MANUAL_REVIEW, "UNVERIFIED_OR_MIXED_ROUTE")
    return result(DecisionCode.LOCAL_REVIEW_CANDIDATE, "LOCAL_ROUTE_MATCH", "REVIEW_ONLY")
