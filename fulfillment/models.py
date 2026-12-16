"""Normalized, immutable observations; never a fulfillment authorization."""
from dataclasses import dataclass
from enum import Enum
import re


class DiscoveryError(ValueError):
    """Safe, fixed diagnostics for incomplete or invalid observations."""


def gid(value: object, resource: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        rf"gid://shopify/{resource}/[1-9][0-9]{{0,24}}", value
    ):
        raise DiscoveryError("Invalid Shopify resource identity.")
    return value


@dataclass(frozen=True)
class FulfillmentLine:
    id: str
    order_line_id: str
    variant_id: str | None
    inventory_item_id: str | None
    total: int
    remaining: int
    requires_shipping: bool


@dataclass(frozen=True)
class FulfillmentOrder:
    id: str
    location_id: str | None
    merchant_location_active: bool
    status: str
    request_status: str
    actions: tuple[str, ...]
    has_holds: bool
    delivery_method: str | None
    lines: tuple[FulfillmentLine, ...]


@dataclass(frozen=True)
class OrderObservation:
    shop_id: str
    order_id: str
    observed_at_utc: str
    test: bool
    cancelled: bool
    financial_status: str | None
    fully_paid: bool
    fulfillment_orders: tuple[FulfillmentOrder, ...]
    # Pagination is complete for the *visible* connection only. Shopify scopes
    # and asynchronous routing can hide work; never assert global completeness.
    @property
    def coverage(self) -> str:
        return "VISIBLE_SCOPE_ONLY"


class DecisionCode(str, Enum):
    LOCAL_REVIEW_CANDIDATE = "LOCAL_REVIEW_CANDIDATE"
    BLOCKED = "BLOCKED"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    DEFERRED = "DEFERRED"
    NO_ACTION = "NO_ACTION"
    INCOMPLETE_DISCOVERY = "INCOMPLETE_DISCOVERY"


@dataclass(frozen=True)
class Decision:
    fulfillment_order_id: str | None
    code: DecisionCode
    reasons: tuple[str, ...]
    remaining_units: int

    @property
    def execution_authorized(self) -> bool:
        return False
