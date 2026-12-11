"""Terminal-only formatting of Shopify product and order retrieval results."""
from __future__ import annotations


def show_product_retrieval_started() -> None:
    print("Retrieving products...")


def show_product_retrieval_result(products: list[dict]) -> None:
    """Display products without modifying the provider data."""
    print(f"Products found: {len(products)}")
    print()
    for product in products:
        print("=" * 50)
        print(f"PRODUCT: {product['title']}")
        print(f"ID: {product['id']}")
        print(f"Vendor: {product['vendor'] or 'N/A'}")
        print(f"Status: {product['status']}")
        variant_edges = product["variants"]["edges"]
        print(f"Variants: {len(variant_edges)}")
        print()
        for variant_edge in variant_edges:
            _show_variant(variant_edge["node"])
    print("=" * 50)
    print("Product retrieval test: SUCCESS")
    print()


def _show_variant(variant: dict) -> None:
    print(f"  Variant: {variant['title']}")
    print(f"  SKU: {variant['sku'] or 'NO-SKU'}")
    print(f"  Price: ${variant['price']}")
    print(f"  Inventory: {variant['inventoryQuantity']}")
    print()


def show_order_retrieval_started() -> None:
    print("Retrieving orders...")


def show_order_retrieval_result(orders: list[dict]) -> None:
    """Display order data with the existing CLI fallback labels."""
    print(f"Orders found: {len(orders)}")
    print()
    if not orders:
        print("No orders found yet.")
        print()
    for order in orders:
        _show_order(order)
    print("=" * 50)
    print("Order retrieval test: SUCCESS")
    print()


def _show_order(order: dict) -> None:
    print("=" * 50)
    total_price_set = order.get("totalPriceSet") or {}
    shop_money = total_price_set.get("shopMoney") or {}
    total_amount = shop_money.get("amount") or "0.00"
    currency_code = shop_money.get("currencyCode") or "N/A"
    financial_status = order.get("displayFinancialStatus") or "N/A"
    fulfillment_status = order.get("displayFulfillmentStatus") or "N/A"
    print(f"ORDER: {order['name']}")
    print(f"ID: {order['id']}")
    print(f"Created: {order['createdAt']}")
    print(f"Updated: {order['updatedAt']}")
    print(f"Financial status: {financial_status}")
    print(f"Fulfillment status: {fulfillment_status}")
    print(f"Total: ${total_amount} {currency_code}")
    line_item_edges = order.get("lineItems", {}).get("edges", [])
    print(f"Line items: {len(line_item_edges)}")
    print()
    for line_item_edge in line_item_edges:
        _show_line_item(line_item_edge["node"], currency_code)


def _show_line_item(line_item: dict, currency_code: str) -> None:
    variant = line_item.get("variant") or {}
    unit_price_set = line_item.get("originalUnitPriceSet") or {}
    unit_shop_money = unit_price_set.get("shopMoney") or {}
    unit_amount = unit_shop_money.get("amount") or "0.00"
    unit_currency = unit_shop_money.get("currencyCode") or currency_code
    print(f"  Item: {line_item['title']}")
    print(f"  SKU: {line_item.get('sku') or 'NO-SKU'}")
    print(f"  Quantity: {line_item['quantity']}")
    print(f"  Unit price: ${unit_amount} {unit_currency}")
    print(f"  Variant ID: {variant.get('id') or 'N/A'}")
    print()
