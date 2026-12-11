"""V2.8D/18A: offline single-item dispatch and recovery rehearsal."""
from __future__ import annotations
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from supplier.lifecycle.cj_lab_simulated_execution import (
    SimulationError, CLAIMED, inspect_simulation, recover_simulation, run_simulation,
)

PREPARATION_DB = ROOT/'data'/'cj_lab_preparation.db'
SIMULATION_DB = ROOT/'data'/'cj_lab_simulation.db'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--simulate', action='store_true')
    modes.add_argument('--inspect', action='store_true')
    modes.add_argument('--recover', action='store_true')
    parser.add_argument('--preparation-id')
    parser.add_argument('--evidence-sha256')
    parser.add_argument('--confirm')
    args = parser.parse_args(argv)
    print('SHOPIFY AUTOMATION LAB — V2.8D/18A OFFLINE EXECUTION SIMULATION')
    print('SIMULATED PROVIDER ONLY | NO FRESH LIVE SUPPLIER OR SHOPIFY OBSERVATION')
    print('NETWORK CALLS: 0 | CJ WRITES: 0 | SHOPIFY WRITES: 0')
    print('INVENTORY AUTHORITY VERIFIED: False | SHOPIFY WRITE AUTHORIZED: False')
    print('EXECUTABLE SHOPIFY REQUEST GENERATED: False')
    if (args.inspect and any(v is not None for v in (args.preparation_id,args.evidence_sha256,args.confirm))
        or not args.inspect and not (args.preparation_id and args.evidence_sha256)
        or args.simulate and not args.confirm or not args.simulate and args.confirm is not None):
        print('STATUS: BLOCKED — invalid mode or consent fields')
        return 2
    try:
        if args.inspect:
            state = inspect_simulation(PREPARATION_DB,SIMULATION_DB)
            print('ACTION: READ-ONLY INSPECTION')
        else:
            kw = dict(preparation_db=PREPARATION_DB,simulation_db=SIMULATION_DB,
                      preparation_id=args.preparation_id,evidence_sha256=args.evidence_sha256)
            if args.simulate:
                state, new = run_simulation(**kw,consent=args.confirm)
                print('ACTION:', 'NEW SIMULATION' if new else 'EXISTING CLAIM — NO REDISPATCH')
            else:
                state = recover_simulation(**kw)
                print('ACTION: SIMULATED READBACK RECOVERY — NO REDISPATCH')
        if state is None:
            print('STATUS: NO_SIMULATION')
            return 0
        print('STATUS:', state.state)
        print('PREPARATION ID:', state.preparation_id)
        print('EVIDENCE SHA256:', state.evidence_sha256)
        print('DISPATCH CLAIMS:', state.dispatch_claims)
        print('FAKE EFFECTS COMMITTED:', state.fake_effects_committed)
        print('FAKE AVAILABLE:', state.fake_available)
        print('LIVE EXECUTION AUTHORIZATION: NOT RECORDED')
        return 2 if state.state == CLAIMED else 0
    except SimulationError as exc:
        print('STATUS: BLOCKED | REASON:', exc)
        return 2
    except Exception:
        print('STATUS: BLOCKED — local simulation unavailable; inspect before proceeding')
        return 2


if __name__=='__main__':
    raise SystemExit(main())
