"""Explicit routing rules; no supplier API, implicit SKU mapping or fallback."""
from dataclasses import dataclass
from enum import Enum

from fulfillment.models import FulfillmentLine, gid


class Route(str, Enum):
    LOCAL = "LOCAL"
    SUPPLIER_BLOCKED = "SUPPLIER_BLOCKED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class LocalRoute:
    location_id: str
    variant_id: str
    inventory_item_id: str

    def __post_init__(self):
        gid(self.location_id, "Location")
        gid(self.variant_id, "ProductVariant")
        gid(self.inventory_item_id, "InventoryItem")


@dataclass(frozen=True)
class RoutingPolicy:
    local_routes: tuple[LocalRoute, ...] = ()
    supplier_variant_ids: tuple[str, ...] = ()

    def __post_init__(self):
        if type(self.local_routes) is not tuple or any(
            not isinstance(route, LocalRoute) for route in self.local_routes
        ) or type(self.supplier_variant_ids) is not tuple:
            raise ValueError("Routing configuration must use immutable tuples.")
        for variant_id in self.supplier_variant_ids:
            gid(variant_id, "ProductVariant")
        # Ambiguous or overlapping route configuration is rejected at creation.
        keys = [(r.location_id, r.variant_id) for r in self.local_routes]
        if len(keys) != len(set(keys)) or len(self.supplier_variant_ids) != len(set(self.supplier_variant_ids)):
            raise ValueError("Duplicate route configuration.")
        if any(r.variant_id in self.supplier_variant_ids for r in self.local_routes):
            raise ValueError("Local and supplier routes overlap.")

    def classify(self, location_id: str | None, line: FulfillmentLine) -> Route:
        if line.variant_id in self.supplier_variant_ids:
            return Route.SUPPLIER_BLOCKED
        if any((location_id, line.variant_id, line.inventory_item_id) ==
               (r.location_id, r.variant_id, r.inventory_item_id) for r in self.local_routes):
            return Route.LOCAL
        return Route.UNKNOWN
