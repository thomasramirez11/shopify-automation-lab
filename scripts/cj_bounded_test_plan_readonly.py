"""Preview one bounded test inventory scenario. No executable plan or writes."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cj_linked_supplier_report_readonly import load_linked_report
from supplier.lifecycle.cj_bounded_test_plan import TestPlanError, rehearse_inventory, validate_lab_options
from supplier.lifecycle.cj_linked_readonly import CJLinkedReadError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--vid', required=True)
    parser.add_argument('--origin', required=True)
    parser.add_argument('--destination', required=True)
    parser.add_argument('--area', required=True, help='Exact CJ warehouse area ID')
    parser.add_argument('--max-test-units', type=int, required=True, help='Rehearsal cap, 1–5')
    parser.add_argument('--read', action='store_true')
    args = parser.parse_args(argv)
    print('SHOPIFY AUTOMATION LAB — V2.8D/14 BOUNDED LAB INVENTORY REHEARSAL')
    print('MODE: HYPOTHETICAL DRAFT SCENARIO | NO EXECUTABLE PLAN')
    print('CJ ORDER/INVENTORY WRITES: 0 | SHOPIFY WRITES: 0 | SQLITE WRITES: 0')
    if not args.read:
        print('STATUS: NOT RUN — add --read to request fresh supplier and Shopify evidence')
        return 0
    try:
        validate_lab_options(area_id=args.area, max_lab_units=args.max_test_units)
        if not re.fullmatch(r'[0-9]{4,30}', args.vid) or any(
            not re.fullmatch(r'[A-Z]{2}', code) for code in (args.origin, args.destination)):
            raise TestPlanError('Exact CJ VID and uppercase country codes required')
        report = load_linked_report(vid=args.vid, origin=args.origin, destination=args.destination)
        rehearsal = rehearse_inventory(report, area_id=args.area, max_lab_units=args.max_test_units)
    except (TestPlanError, CJLinkedReadError) as exc:
        print('STATUS: BLOCKED')
        print('REASON:', exc)
        return 2
    except Exception:
        print('STATUS: BLOCKED — authenticated read-only evidence unavailable')
        return 2
    print('STATUS:', rehearsal.status.value)
    print('LINK STATUS:', rehearsal.source_status.value)
    print('SKU:', rehearsal.sku)
    print('CJ VID:', rehearsal.vid)
    print('SHOPIFY VARIANT:', rehearsal.shopify_variant_id)
    print('SHOPIFY INVENTORY ITEM:', rehearsal.shopify_inventory_item_id)
    print('ATTESTATION SHA256:', rehearsal.evidence_sha256)
    print('ORIGIN / DESTINATION / AREA:', rehearsal.origin, '/', rehearsal.destination, '/', rehearsal.area_id)
    print('CJ-MANAGED OBSERVED:', rehearsal.cj_managed_observed)
    print('CJ-ONLY REVIEW QUANTITY:', rehearsal.review_quantity)
    print('LAB CAP:', rehearsal.max_lab_units)
    print('HYPOTHETICAL DRAFT QUANTITY:', rehearsal.hypothetical_draft_quantity)
    print('INVENTORY AUTHORITY VERIFIED:', rehearsal.inventory_authority_verified)
    print('SUPPLIER SOURCE TIMESTAMP VERIFIED:', rehearsal.supplier_source_timestamp_verified)
    print('FULFILLMENT GUARANTEED:', rehearsal.fulfillment_guaranteed)
    print('SHOPIFY TARGET GENERATED:', rehearsal.shopify_target_quantity is not None)
    print('SHOPIFY WRITE AUTHORIZED:', rehearsal.shopify_write_authorized)
    print('RESULT: REHEARSAL COMPLETE — NO EXECUTABLE PLAN / WRITES')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
