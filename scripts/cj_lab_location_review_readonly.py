"""V2.8D/16: review one pinned lab inventory location; never execute."""
from __future__ import annotations
import argparse
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.cj_linked_supplier_report_readonly import load_linked_report
from supplier.lifecycle.cj_lab_location_review import (
    DOMAIN, LabLocationError, review_lab_location, validate_scope,
)


def make_shopify_client():
    from config.settings import (SHOPIFY_STORE_DOMAIN, SHOPIFY_CLIENT_ID,
        SHOPIFY_CLIENT_SECRET, SHOPIFY_API_VERSION)
    from shopify.client import ShopifyClient
    if SHOPIFY_STORE_DOMAIN != DOMAIN:
        raise LabLocationError('Configured store is not the pinned development store')
    return ShopifyClient(SHOPIFY_STORE_DOMAIN, SHOPIFY_CLIENT_ID, SHOPIFY_CLIENT_SECRET, SHOPIFY_API_VERSION)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--vid', required=True)
    parser.add_argument('--location-id', required=True)
    parser.add_argument('--max-test-units', required=True, type=int)
    parser.add_argument('--read', action='store_true')
    args = parser.parse_args(argv)
    print('SHOPIFY AUTOMATION LAB — V2.8D/16 PINNED LAB LOCATION REVIEW')
    print('MODE: READ ONLY | CJ / SHOPIFY / SQLITE WRITES: 0')
    if not args.read:
        print('STATUS: NOT RUN — add --read')
        return 0
    try:
        validate_scope(vid=args.vid, location_id=args.location_id, cap=args.max_test_units)
        report = load_linked_report(vid=args.vid, origin='US', destination='US')
        review = review_lab_location(report, make_shopify_client(), location_id=args.location_id,
                                     cap=args.max_test_units)
    except LabLocationError as exc:
        print('STATUS: BLOCKED | REASON:', exc)
        return 2
    except Exception:
        print('STATUS: BLOCKED — fresh authenticated evidence unavailable or invalid')
        return 2
    print('STATUS: LAB_LOCATION_REVIEW_READY')
    print('SHOP:', review.shop_id)
    print('SKU:', review.sku)
    print('CJ VID / AREA:', review.cj_vid, '/', review.area_id)
    print('SHOPIFY VARIANT:', review.variant_id)
    print('SHOPIFY INVENTORY ITEM:', review.inventory_item_id)
    print('SHOPIFY LOCATION:', review.location_id)
    print('AVAILABLE BASELINE (TWO READS):', review.baseline_available)
    print('CJ-MANAGED OBSERVED:', review.managed_observed)
    print('HYPOTHETICAL LAB QUANTITY:', review.hypothetical_quantity)
    print('CJ RETRIEVED AT UTC:', report.stock.captured_at_utc.isoformat())
    print('REVIEW SHA256:', review.review_sha256)
    print('INVENTORY AUTHORITY VERIFIED: False | SHOPIFY TARGET GENERATED: False')
    print('OPERATOR EXECUTION AUTHORIZATION: NOT RECORDED')
    print('SHOPIFY WRITE AUTHORIZED: False | RESULT: READ-ONLY REVIEW COMPLETE')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
