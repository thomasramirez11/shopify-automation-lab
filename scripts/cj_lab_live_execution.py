"""V2.8D/18B: pinned one-item lab execution; default is never dispatch.

Read-only review and recovery are distinct from explicit live execution.
"""
from __future__ import annotations
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.cj_lab_location_review_readonly import make_shopify_client, load_linked_report
from supplier.lifecycle.cj_lab_location_review import VID, LOCATION, review_lab_location
from supplier.lifecycle import cj_lab_live_execution as live

PREPARATION = ROOT/'data'/'cj_lab_preparation.db'
SIMULATION = ROOT/'data'/'cj_lab_simulation.db'
JOURNAL = ROOT/'data'/'cj_lab_live_execution.db'


def show_scope(rec):
    print('PREPARATION ID:', rec.preparation_id)
    print('PREPARATION EVIDENCE SHA256:', rec.evidence_sha256)
    print('REQUEST SHA256:', live.request_sha(rec))
    print('SHOP:', rec.review.shop_id)
    print('SKU:', rec.review.sku)
    print('INVENTORY ITEM:', rec.review.inventory_item_id)
    print('LOCATION:', rec.review.location_id)
    print('API VERSION:', live.API_VERSION)
    print('LAB CHANGE: 0 -> 5 | ATOMIC EXPECTED QUANTITY: 0')
    print('IDEMPOTENCY KEY:', rec.preparation_id)
    print('INVENTORY AUTHORITY VERIFIED: False | COMMERCIAL SYNC: NOT AUTHORIZED')


def fresh():
    client = make_shopify_client()
    live.check_client(client)
    report = load_linked_report(vid=VID,origin='US',destination='US')
    review = review_lab_location(report,client,location_id=LOCATION,cap=5)
    return client,review,report.stock.captured_at_utc


def observe():
    try:
        q = live.read_quantity(make_shopify_client())
    except Exception:
        print('READBACK: UNAVAILABLE — NO REDISPATCH')
        return False
    print('INDEPENDENT AVAILABLE:', q)
    print('READBACK:', live.classify_quantity(q))
    print('READBACK ALONE DOES NOT PROVE MUTATION ATTRIBUTION')
    return q == 5


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    modes=p.add_mutually_exclusive_group(required=True)
    for flag in ('review','execute','inspect','recover'):
        modes.add_argument('--'+flag,action='store_true')
    p.add_argument('--request-sha256')
    p.add_argument('--confirm')
    args=p.parse_args(argv)
    print('SHOPIFY AUTOMATION LAB — V2.8D/18B PINNED ONE-ITEM LAB EXECUTION')
    print('MODE:', 'EXPLICIT LIVE LAB EXECUTION' if args.execute else 'NO MUTATION MODE')
    try:
        live.guard(execute=args.execute)
        if args.execute:
            if not args.request_sha256 or not args.confirm:
                raise live.LiveLabError('Both exact execution consent fields required')
        elif args.request_sha256 is not None or args.confirm is not None:
            raise live.LiveLabError('Consent fields only accepted in explicit execution mode')
        live.safe_path(JOURNAL,PREPARATION,SIMULATION)
        rec=live.load_prepared(PREPARATION,SIMULATION)
        receipt=live.inspect_claim(JOURNAL,rec)
        show_scope(rec)
        print('EXISTING LIVE CLAIM:', receipt or 'NONE')
        if args.inspect:
            print('STATUS: LOCAL JOURNAL INSPECTED | NETWORK CALLS: 0 | SHOPIFY MUTATION ATTEMPTS: 0')
            return 0
        if args.recover:
            if receipt is None:
                raise live.LiveLabError('No live claim exists; recovery cannot dispatch')
            print('STATUS: READBACK ONLY — NO REDISPATCH | SHOPIFY MUTATION ATTEMPTS: 0')
            return 0 if observe() else 2
        if receipt is not None:
            raise live.LiveLabError('Live claim exists; inspect or recover, never resend')
        if args.execute and (args.request_sha256 != live.request_sha(rec) or args.confirm != live.consent(rec)):
            raise live.LiveLabError('Exact request hash and separate live consent required')
        client,review,captured=fresh()
        live.guard(execute=args.execute)  # configuration may load .env
        if live.load_prepared(PREPARATION,SIMULATION) != rec:
            raise live.LiveLabError('Local preparation changed during fresh review')
        live.verify_fresh(rec,review,captured,client)
        print('FRESH REVIEW SHA256:', review.review_sha256)
        print('CJ-MANAGED OBSERVED:', review.managed_observed)
        print('CJ RETRIEVED AT UTC:', captured.isoformat())
        if args.review:
            print('STATUS: LIVE_LAB_REQUEST_REVIEW_READY')
            print('LIVE EXECUTION CONSENT PHRASE:', live.consent(rec))
            print('SHOPIFY WRITE AUTHORIZED: False | SHOPIFY MUTATION ATTEMPTS: 0 | SQLITE WRITES: 0')
            return 0
        result,attempts=live.execute_once(rec=rec,path=JOURNAL,client=client,review=review,
            captured=captured,approved_sha=args.request_sha256,confirmation=args.confirm)
        print('DURABLE RECEIPT:', result)
        print('SHOPIFY MUTATION TRANSPORT INVOCATIONS:', attempts)
        print('AUTOMATIC RETRY: PROHIBITED')
        matched=observe()
        return 0 if result=='ACKNOWLEDGED_NEEDS_READBACK' and matched else 2
    except live.LiveLabError as exc:
        print('STATUS: BLOCKED OR NEEDS INVESTIGATION | REASON:',exc)
    except Exception:
        print('STATUS: BLOCKED OR OUTCOME UNCERTAIN — inspect journal; do not retry')
    print('NO AUTOMATIC REDISPATCH | INSPECT EXISTING JOURNAL BEFORE ANY ACTION')
    return 2


if __name__=='__main__':
    raise SystemExit(main())
