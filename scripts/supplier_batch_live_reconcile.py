"""V2.8C: reconcile a completed live batch with V1; never sends mutations.

Default: check only (no SQLite writes). --record: append one immutable MATCH
only after verifying V2 dispatch/receipt, V1 successful sync/changes, Shopify.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import DATABASE_PATH  # noqa: E402
from scripts.supplier_batch_live_prepare import (  # noqa: E402
    DATABASE as OPERATION_DATABASE, PINNED_SHOP, PINNED_DOMAIN, build_client,
)
from supplier.reconciliation.live_batch_reconcile import (  # noqa: E402
    BatchReconciliationBlocked, evaluate_batch_reconciliation,
    record_batch_reconciliation,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="V2.8C two-item live batch reconciliation (no Shopify mutations)")
    parser.add_argument("--operation-id", required=True, help="Previously dispatched operation UUID")
    parser.add_argument("--v1-sync-run", required=True, type=int,
                        help="V1 success run after the real batch attempt (e.g. 76)")
    parser.add_argument("--record", action="store_true", help="Append one immutable MATCH to operation DB only")
    args = parser.parse_args(argv)
    print("SHOPIFY AUTOMATION LAB — V2.8C DURABLE LIVE BATCH RECONCILIATION")
    print("MODE:", "RECORD VERIFIED MATCH" if args.record else "READ-ONLY PREVIEW")
    print("SHOPIFY MUTATIONS: DISABLED | V1 SQLITE WRITES: 0")
    try:
        proof = evaluate_batch_reconciliation(
            operation_db=OPERATION_DATABASE, v1_db=DATABASE_PATH,
            operation_id=args.operation_id, sync_run_id=args.v1_sync_run,
            client=build_client(), expected_shop_id=PINNED_SHOP,
            expected_shop_domain=PINNED_DOMAIN,
        )
        print("OPERATION:", proof.operation_id)
        print("V1 SUCCESS RUN:", proof.sync_run_id)
        for sku, before, target, observed in proof.items:
            print(f"  {sku}: {before} -> {target}; fresh Shopify={observed}; V1=MATCH")
        print("EVIDENCE SHA256:", proof.evidence_sha256)
        print("STATUS: MATCH — correlated observations, not proof of cause")
        if args.record:
            created = record_batch_reconciliation(operation_db=OPERATION_DATABASE, evidence=proof)
            print("DURABLE RECORD:", "NEW MATCH" if created else "ALREADY MATCHED (IDEMPOTENT)")
        else:
            print("DURABLE RECORD: NOT WRITTEN (preview)")
        print("LIVE SHOPIFY WRITES: 0 | V1 SQLITE WRITES: 0")
        return 0
    except (BatchReconciliationBlocked, ValueError, OSError) as exc:
        # Safe, constant/category diagnostics: never print raw Shopify bodies or tokens.
        print("RESULT: BLOCKED —", str(exc))
        print("NO RECONCILIATION MATCH RECORDED; NEVER RETRY THE MUTATION")
        return 2
    except Exception:
        print("RESULT: BLOCKED — readback or reconciliation unavailable")
        print("NO RECONCILIATION MATCH RECORDED; NEVER RETRY THE MUTATION")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
