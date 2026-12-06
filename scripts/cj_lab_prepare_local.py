"""V2.8D/17: fresh lab review and explicit local consent; no sender."""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.cj_lab_location_review_readonly import make_shopify_client, load_linked_report
from supplier.lifecycle.cj_lab_location_review import VID, LOCATION, review_lab_location
from supplier.lifecycle.cj_lab_preparation import (
    PreparationError, consent_phrase, inspect_preparation, record_preparation,
)

DATABASE = ROOT / 'data' / 'cj_lab_preparation.db'


def _show(rec):
    print('PREPARATION ID:', rec.preparation_id)
    print('STATE:', rec.state)
    print('REVIEW SHA256:', rec.review_sha256)
    print('EVIDENCE SHA256:', rec.evidence_sha256)
    print('RECORDED AT UTC:', rec.recorded_at_utc)
    print('CJ RETRIEVED AT UTC:', rec.cj_retrieved_at_utc)
    print('SKU:', rec.review.sku)
    print('SHOP:', rec.review.shop_id)
    print('INVENTORY ITEM:', rec.review.inventory_item_id)
    print('LOCATION:', rec.review.location_id)
    print('HYPOTHETICAL CHANGE:', rec.review.baseline_available, '->', rec.review.hypothetical_quantity)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--read', action='store_true')
    mode.add_argument('--record', action='store_true')
    mode.add_argument('--inspect', action='store_true')
    p.add_argument('--review-sha256')
    p.add_argument('--confirm')
    args = p.parse_args(argv)
    print('SHOPIFY AUTOMATION LAB — V2.8D/17 LOCAL LAB PREPARATION')
    print('CJ/SHOPIFY MUTATIONS: HARD DISABLED | NO EXECUTABLE REQUEST')
    if os.environ.get('SUPPLIER_SYNC_LIVE_WRITES') is not None:
        print('STATUS: BLOCKED — remove live-write environment switch')
        return 2
    if args.record != bool(args.review_sha256 and args.confirm) or (
        not args.record and (args.review_sha256 is not None or args.confirm is not None)):
        print('STATUS: BLOCKED — record requires both consent fields; other modes reject them')
        return 2
    try:
        if args.inspect:
            rec = inspect_preparation(DATABASE)
            print('STATUS:', 'LOCAL_PREPARATION_INSPECTED' if rec else 'NO_PREPARATION')
            if rec:
                _show(rec)
            print('NETWORK CALLS: 0 | SQLITE RECORDS INSERTED: 0')
        else:
            # Never accept serialized review data from the CLI. Re-observe both providers.
            report = load_linked_report(vid=VID, origin='US', destination='US')
            r = review_lab_location(report, make_shopify_client(), location_id=LOCATION, cap=5)
            if os.environ.get('SUPPLIER_SYNC_LIVE_WRITES') is not None:
                raise PreparationError('Live-write switch present after configuration load')
            print('REVIEW SHA256:', r.review_sha256)
            print('CJ-MANAGED OBSERVED:', r.managed_observed)
            print('HYPOTHETICAL CHANGE:', r.baseline_available, '->', r.hypothetical_quantity)
            if args.read:
                existing = inspect_preparation(DATABASE)
                print('STATUS: LOCAL_PREPARATION_REVIEW_ONLY')
                print('EXISTING PREPARATION:', 'PRESENT' if existing else 'NONE')
                print('LOCAL CONSENT PHRASE:', consent_phrase(r))
                print('SQLITE RECORDS INSERTED: 0')
            else:
                rec, inserted = record_preparation(path=DATABASE, review=r,
                    approved_sha256=args.review_sha256, consent=args.confirm,
                    captured_at_utc=report.stock.captured_at_utc)
                print('STATUS:', 'LOCAL_PREPARATION_RECORDED' if inserted else 'ALREADY_RECORDED')
                _show(rec)
                print('SQLITE RECORDS INSERTED:', int(inserted))
        print('INVENTORY AUTHORITY VERIFIED: False')
        print('EXECUTABLE SHOPIFY REQUEST GENERATED: False')
        print('SHOPIFY WRITE AUTHORIZED: False | SHOPIFY WRITES: 0')
        return 0
    except PreparationError as exc:
        print('STATUS: BLOCKED | REASON:', exc)
        return 2
    except Exception:
        print('STATUS: BLOCKED — fresh review or local registry unavailable; inspect before retry')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
