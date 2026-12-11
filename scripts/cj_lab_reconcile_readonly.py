"""V2.8D/19: correlate the lab receipt, live readback and V1 inventory history."""
from __future__ import annotations
import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))
from scripts.cj_lab_location_review_readonly import make_shopify_client
from supplier.lifecycle import cj_lab_reconciliation as recon
from supplier.lifecycle import cj_lab_live_execution as live

PATHS=dict(prep=ROOT/'data/cj_lab_preparation.db',sim=ROOT/'data/cj_lab_simulation.db',
           journal=ROOT/'data/cj_lab_live_execution.db',v1=ROOT/'data/shopify.db',
           output=ROOT/'data/cj_lab_reconciliation.db')


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    modes=p.add_mutually_exclusive_group(required=True)
    for flag in ('read','record','inspect'):
        modes.add_argument('--'+flag,action='store_true')
    p.add_argument('--sync-run',type=int)
    a=p.parse_args(argv)
    if (a.inspect and a.sync_run is not None) or (not a.inspect and a.sync_run is None):
        p.error('--sync-run is required only for --read or --record')
    print('SHOPIFY AUTOMATION LAB — V2.8D/19 LAB RECONCILIATION')
    print('CJ CALLS: 0 | SHOPIFY MUTATIONS: 0 | EXISTING SQLITE DATABASE WRITES: 0')
    try:
        live.guard()
        if a.inspect:
            e=recon.inspect(**PATHS); new=False
            print('MODE: OFFLINE INSPECTION | NETWORK CALLS: 0')
            if e is None:
                print('STATUS: NO RECONCILIATION'); return 0
        elif a.record:
            e,new=recon.record(**PATHS,run_id=a.sync_run,client_factory=make_shopify_client)
        else:
            e=recon.evaluate(**PATHS,run_id=a.sync_run,client_factory=make_shopify_client); new=False
        print('STATUS: MATCH')
        print('PREPARATION ID:',e['claim']['preparation_id'])
        print('REQUEST SHA256:',e['claim']['request_sha256'])
        print('DURABLE RECEIPT:',e['claim']['receipt'])
        print('V1 SYNC RUN:',e['v1']['run_id'])
        print('V1 CHANGE ID:',e['v1']['change_id'])
        print('V1 INVENTORY TRANSITION: 0 -> 5')
        print('INDEPENDENT LOCATION AVAILABLE:',e['location_quantity'])
        print('OBSERVED AT UTC:',e['observed_at_utc'])
        print('RECONCILIATION SHA256:',live.digest(e))
        print('DURABLE RECORD:', 'NEW MATCH' if new else 'EXISTING MATCH' if a.record or a.inspect else 'NOT WRITTEN')
        print('LOCAL RECONCILIATION RECORDS INSERTED:',int(new))
        print('MUTATION ATTRIBUTION PROVEN: False | COMMERCIAL AUTHORITY VERIFIED: False')
        return 0
    except (recon.ReconciliationError,live.LiveLabError) as exc:
        print('STATUS: BLOCKED | REASON:',exc)
    except Exception:
        print('STATUS: BLOCKED — reconciliation evidence unavailable or invalid')
    print('DO NOT REDISPATCH OR RESET THE LIVE JOURNAL')
    return 2


if __name__=='__main__':
    raise SystemExit(main())
