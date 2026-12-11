"""Exact CLI characterization snapshots captured from the pre-refactor presenter."""
from copy import deepcopy

import pytest

from presentation import terminal_presenter


# Include partial stdout on malformed input to preserve failure timing.
CASES = [('product_start', 'show_product_retrieval_started', (), 'Retrieving products...\n', None),
 ('order_start', 'show_order_retrieval_started', (), 'Retrieving orders...\n', None),
 ('empty_products',
  'show_product_retrieval_result',
  ([],),
  'Products found: 0\n'
  '\n'
  '==================================================\n'
  'Product retrieval test: SUCCESS\n'
  '\n',
  None),
 ('empty_orders',
  'show_order_retrieval_result',
  ([],),
  'Orders found: 0\n'
  '\n'
  'No orders found yet.\n'
  '\n'
  '==================================================\n'
  'Order retrieval test: SUCCESS\n'
  '\n',
  None),
 ('product',
  'show_product_retrieval_result',
  ([{'id': 'p1',
     'title': 'Hoodie',
     'vendor': 'Vendor',
     'status': 'DRAFT',
     'variants': {'edges': [{'node': {'title': 'XS',
                                      'sku': 'SKU-1',
                                      'price': '10.25',
                                      'inventoryQuantity': 5}}]}}],),
  'Products found: 1\n'
  '\n'
  '==================================================\n'
  'PRODUCT: Hoodie\n'
  'ID: p1\n'
  'Vendor: Vendor\n'
  'Status: DRAFT\n'
  'Variants: 1\n'
  '\n'
  '  Variant: XS\n'
  '  SKU: SKU-1\n'
  '  Price: $10.25\n'
  '  Inventory: 5\n'
  '\n'
  '==================================================\n'
  'Product retrieval test: SUCCESS\n'
  '\n',
  None),
 ('product_fallback',
  'show_product_retrieval_result',
  ([{'id': 'p1',
     'title': 'Hoodie',
     'vendor': '',
     'status': 'DRAFT',
     'variants': {'edges': [{'node': {'title': 'XS',
                                      'sku': None,
                                      'price': '10.25',
                                      'inventoryQuantity': 0}}]}}],),
  'Products found: 1\n'
  '\n'
  '==================================================\n'
  'PRODUCT: Hoodie\n'
  'ID: p1\n'
  'Vendor: N/A\n'
  'Status: DRAFT\n'
  'Variants: 1\n'
  '\n'
  '  Variant: XS\n'
  '  SKU: NO-SKU\n'
  '  Price: $10.25\n'
  '  Inventory: 0\n'
  '\n'
  '==================================================\n'
  'Product retrieval test: SUCCESS\n'
  '\n',
  None),
 ('multiple_products',
  'show_product_retrieval_result',
  ([{'id': 'p1',
     'title': 'Hoodie',
     'vendor': 'Vendor',
     'status': 'DRAFT',
     'variants': {'edges': [{'node': {'title': 'XS',
                                      'sku': 'SKU-1',
                                      'price': '10.25',
                                      'inventoryQuantity': 5}}]}},
    {'id': 'p1',
     'title': 'Cap',
     'vendor': 'Vendor',
     'status': 'DRAFT',
     'variants': {'edges': []}}],),
  'Products found: 2\n'
  '\n'
  '==================================================\n'
  'PRODUCT: Hoodie\n'
  'ID: p1\n'
  'Vendor: Vendor\n'
  'Status: DRAFT\n'
  'Variants: 1\n'
  '\n'
  '  Variant: XS\n'
  '  SKU: SKU-1\n'
  '  Price: $10.25\n'
  '  Inventory: 5\n'
  '\n'
  '==================================================\n'
  'PRODUCT: Cap\n'
  'ID: p1\n'
  'Vendor: Vendor\n'
  'Status: DRAFT\n'
  'Variants: 0\n'
  '\n'
  '==================================================\n'
  'Product retrieval test: SUCCESS\n'
  '\n',
  None),
 ('missing_product_title',
  'show_product_retrieval_result',
  ([{'id': 'p1',
     'vendor': 'Vendor',
     'status': 'DRAFT',
     'variants': {'edges': [{'node': {'title': 'XS',
                                      'sku': 'SKU-1',
                                      'price': '10.25',
                                      'inventoryQuantity': 5}}]}}],),
  'Products found: 1\n\n==================================================\n',
  ('KeyError', "'title'")),
 ('missing_variant_inventory',
  'show_product_retrieval_result',
  ([{'id': 'p1',
     'title': 'Hoodie',
     'vendor': 'Vendor',
     'status': 'DRAFT',
     'variants': {'edges': [{'node': {'title': 'XS', 'sku': 'SKU-1', 'price': '10.25'}}]}}],),
  'Products found: 1\n'
  '\n'
  '==================================================\n'
  'PRODUCT: Hoodie\n'
  'ID: p1\n'
  'Vendor: Vendor\n'
  'Status: DRAFT\n'
  'Variants: 1\n'
  '\n'
  '  Variant: XS\n'
  '  SKU: SKU-1\n'
  '  Price: $10.25\n',
  ('KeyError', "'inventoryQuantity'")),
 ('order',
  'show_order_retrieval_result',
  ([{'name': '#1',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': 'PAID',
     'displayFulfillmentStatus': 'UNFULFILLED',
     'totalPriceSet': {'shopMoney': {'amount': '20.50', 'currencyCode': 'USD'}},
     'lineItems': {'edges': [{'node': {'title': 'Hoodie',
                                       'sku': 'SKU-1',
                                       'quantity': 2,
                                       'variant': {'id': 'v1'},
                                       'originalUnitPriceSet': {'shopMoney': {'amount': '10.25',
                                                                              'currencyCode': 'USD'}}}}]}}],),
  'Orders found: 1\n'
  '\n'
  '==================================================\n'
  'ORDER: #1\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: PAID\n'
  'Fulfillment status: UNFULFILLED\n'
  'Total: $20.50 USD\n'
  'Line items: 1\n'
  '\n'
  '  Item: Hoodie\n'
  '  SKU: SKU-1\n'
  '  Quantity: 2\n'
  '  Unit price: $10.25 USD\n'
  '  Variant ID: v1\n'
  '\n'
  '==================================================\n'
  'Order retrieval test: SUCCESS\n'
  '\n',
  None),
 ('order_missing_money',
  'show_order_retrieval_result',
  ([{'name': '#1',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': None,
     'displayFulfillmentStatus': '',
     'totalPriceSet': None,
     'lineItems': {'edges': [{'node': {'title': 'Hoodie',
                                       'sku': 'SKU-1',
                                       'quantity': 2,
                                       'variant': {'id': 'v1'},
                                       'originalUnitPriceSet': {'shopMoney': {'amount': '10.25',
                                                                              'currencyCode': 'USD'}}}}]}}],),
  'Orders found: 1\n'
  '\n'
  '==================================================\n'
  'ORDER: #1\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: N/A\n'
  'Fulfillment status: N/A\n'
  'Total: $0.00 N/A\n'
  'Line items: 1\n'
  '\n'
  '  Item: Hoodie\n'
  '  SKU: SKU-1\n'
  '  Quantity: 2\n'
  '  Unit price: $10.25 USD\n'
  '  Variant ID: v1\n'
  '\n'
  '==================================================\n'
  'Order retrieval test: SUCCESS\n'
  '\n',
  None),
 ('line_fallback',
  'show_order_retrieval_result',
  ([{'name': '#1',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': 'PAID',
     'displayFulfillmentStatus': 'UNFULFILLED',
     'totalPriceSet': {'shopMoney': {'amount': '20.50', 'currencyCode': 'USD'}},
     'lineItems': {'edges': [{'node': {'title': 'Hoodie',
                                       'sku': '',
                                       'quantity': 2,
                                       'variant': None,
                                       'originalUnitPriceSet': None}}]}}],),
  'Orders found: 1\n'
  '\n'
  '==================================================\n'
  'ORDER: #1\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: PAID\n'
  'Fulfillment status: UNFULFILLED\n'
  'Total: $20.50 USD\n'
  'Line items: 1\n'
  '\n'
  '  Item: Hoodie\n'
  '  SKU: NO-SKU\n'
  '  Quantity: 2\n'
  '  Unit price: $0.00 USD\n'
  '  Variant ID: N/A\n'
  '\n'
  '==================================================\n'
  'Order retrieval test: SUCCESS\n'
  '\n',
  None),
 ('line_currency_fallback',
  'show_order_retrieval_result',
  ([{'name': '#1',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': 'PAID',
     'displayFulfillmentStatus': 'UNFULFILLED',
     'totalPriceSet': {'shopMoney': {'amount': '20.50', 'currencyCode': 'USD'}},
     'lineItems': {'edges': [{'node': {'title': 'Hoodie',
                                       'sku': 'SKU-1',
                                       'quantity': 2,
                                       'variant': {'id': 'v1'},
                                       'originalUnitPriceSet': {'shopMoney': {'amount': '9.00',
                                                                              'currencyCode': None}}}}]}}],),
  'Orders found: 1\n'
  '\n'
  '==================================================\n'
  'ORDER: #1\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: PAID\n'
  'Fulfillment status: UNFULFILLED\n'
  'Total: $20.50 USD\n'
  'Line items: 1\n'
  '\n'
  '  Item: Hoodie\n'
  '  SKU: SKU-1\n'
  '  Quantity: 2\n'
  '  Unit price: $9.00 USD\n'
  '  Variant ID: v1\n'
  '\n'
  '==================================================\n'
  'Order retrieval test: SUCCESS\n'
  '\n',
  None),
 ('multiple_orders',
  'show_order_retrieval_result',
  ([{'name': '#1',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': 'PAID',
     'displayFulfillmentStatus': 'UNFULFILLED',
     'totalPriceSet': {'shopMoney': {'amount': '20.50', 'currencyCode': 'USD'}},
     'lineItems': {'edges': [{'node': {'title': 'Hoodie',
                                       'sku': 'SKU-1',
                                       'quantity': 2,
                                       'variant': {'id': 'v1'},
                                       'originalUnitPriceSet': {'shopMoney': {'amount': '10.25',
                                                                              'currencyCode': 'USD'}}}}]}},
    {'name': '#2',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': 'PAID',
     'displayFulfillmentStatus': 'UNFULFILLED',
     'totalPriceSet': {'shopMoney': {'amount': '20.50', 'currencyCode': 'USD'}},
     'lineItems': {'edges': []}}],),
  'Orders found: 2\n'
  '\n'
  '==================================================\n'
  'ORDER: #1\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: PAID\n'
  'Fulfillment status: UNFULFILLED\n'
  'Total: $20.50 USD\n'
  'Line items: 1\n'
  '\n'
  '  Item: Hoodie\n'
  '  SKU: SKU-1\n'
  '  Quantity: 2\n'
  '  Unit price: $10.25 USD\n'
  '  Variant ID: v1\n'
  '\n'
  '==================================================\n'
  'ORDER: #2\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: PAID\n'
  'Fulfillment status: UNFULFILLED\n'
  'Total: $20.50 USD\n'
  'Line items: 0\n'
  '\n'
  '==================================================\n'
  'Order retrieval test: SUCCESS\n'
  '\n',
  None),
 ('missing_line_items',
  'show_order_retrieval_result',
  ([{'name': '#1',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': 'PAID',
     'displayFulfillmentStatus': 'UNFULFILLED',
     'totalPriceSet': {'shopMoney': {'amount': '20.50', 'currencyCode': 'USD'}}}],),
  'Orders found: 1\n'
  '\n'
  '==================================================\n'
  'ORDER: #1\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: PAID\n'
  'Fulfillment status: UNFULFILLED\n'
  'Total: $20.50 USD\n'
  'Line items: 0\n'
  '\n'
  '==================================================\n'
  'Order retrieval test: SUCCESS\n'
  '\n',
  None),
 ('null_line_items',
  'show_order_retrieval_result',
  ([{'name': '#1',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': 'PAID',
     'displayFulfillmentStatus': 'UNFULFILLED',
     'totalPriceSet': {'shopMoney': {'amount': '20.50', 'currencyCode': 'USD'}},
     'lineItems': None}],),
  'Orders found: 1\n'
  '\n'
  '==================================================\n'
  'ORDER: #1\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: PAID\n'
  'Fulfillment status: UNFULFILLED\n'
  'Total: $20.50 USD\n',
  ('AttributeError', "'NoneType' object has no attribute 'get'")),
 ('missing_line_title',
  'show_order_retrieval_result',
  ([{'name': '#1',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': 'PAID',
     'displayFulfillmentStatus': 'UNFULFILLED',
     'totalPriceSet': {'shopMoney': {'amount': '20.50', 'currencyCode': 'USD'}},
     'lineItems': {'edges': [{'node': {'sku': 'SKU-1',
                                       'quantity': 2,
                                       'variant': {'id': 'v1'},
                                       'originalUnitPriceSet': {'shopMoney': {'amount': '10.25',
                                                                              'currencyCode': 'USD'}}}}]}}],),
  'Orders found: 1\n'
  '\n'
  '==================================================\n'
  'ORDER: #1\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: PAID\n'
  'Fulfillment status: UNFULFILLED\n'
  'Total: $20.50 USD\n'
  'Line items: 1\n'
  '\n',
  ('KeyError', "'title'")),
 ('mixed_currency',
  'show_order_retrieval_result',
  ([{'name': '#1',
     'id': 'o1',
     'createdAt': 'created',
     'updatedAt': 'updated',
     'displayFinancialStatus': 'PAID',
     'displayFulfillmentStatus': 'UNFULFILLED',
     'totalPriceSet': {'shopMoney': {'amount': '20.50', 'currencyCode': 'USD'}},
     'lineItems': {'edges': [{'node': {'title': 'Hoodie',
                                       'sku': 'SKU-1',
                                       'quantity': 2,
                                       'variant': {'id': 'v1'},
                                       'originalUnitPriceSet': {'shopMoney': {'amount': '8',
                                                                              'currencyCode': 'EUR'}}}}]}}],),
  'Orders found: 1\n'
  '\n'
  '==================================================\n'
  'ORDER: #1\n'
  'ID: o1\n'
  'Created: created\n'
  'Updated: updated\n'
  'Financial status: PAID\n'
  'Fulfillment status: UNFULFILLED\n'
  'Total: $20.50 USD\n'
  'Line items: 1\n'
  '\n'
  '  Item: Hoodie\n'
  '  SKU: SKU-1\n'
  '  Quantity: 2\n'
  '  Unit price: $8 EUR\n'
  '  Variant ID: v1\n'
  '\n'
  '==================================================\n'
  'Order retrieval test: SUCCESS\n'
  '\n',
  None)]


@pytest.mark.parametrize("name,method,args,expected,error", CASES, ids=[c[0] for c in CASES])
def test_retrieval_output_contract(name, method, args, expected, error, capsys):
    supplied = deepcopy(args)
    fn = getattr(terminal_presenter, method)
    if error is None:
        assert fn(*supplied) is None
    else:
        error_type = {"KeyError": KeyError, "AttributeError": AttributeError, "TypeError": TypeError}[error[0]]
        with pytest.raises(error_type) as exc:
            fn(*supplied)
        assert str(exc.value) == error[1]
    captured = capsys.readouterr()
    assert captured.out == expected
    assert captured.err == ""
    assert supplied == args
