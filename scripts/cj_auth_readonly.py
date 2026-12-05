"""V2.8D/3 CJ authentication diagnostic. Does NOT call Shopify."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from supplier.adapters.cj_auth import CJAuthClient, CJAuthError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CJ authenticated read-only connection check")
    parser.add_argument("--check", action="store_true", help="Make two real CJ API requests: token + settings")
    args = parser.parse_args(argv)
    print("SHOPIFY AUTOMATION LAB — V2.8D/3 CJ AUTHENTICATION")
    print("SHOPIFY NETWORK: 0 | SHOPIFY WRITES: 0 | ORDER/PAYMENT CALLS: 0")
    print("CJ TOKEN STORAGE: PROCESS MEMORY ONLY | SECRET OUTPUT: DISABLED")
    if not args.check:
        print("STATUS: NOT RUN — supply --check for real CJ read-only connection verification")
        return 0
    load_dotenv(ROOT / ".env", override=False)
    key = os.environ.get("CJ_API_KEY")
    try:
        with CJAuthClient(api_key=key) as cj:
            check = cj.check_read_only_account()
    except CJAuthError as exc:
        print("STATUS: BLOCKED")
        print("REASON:", str(exc))  # all exceptions are fixed/sanitized
        print("CJ ORDER / INVENTORY WRITES: 0 | SHOPIFY WRITES: 0")
        return 2
    print("STATUS: CJ_AUTHENTICATED_READ_ONLY")
    print("CJ ACCOUNT SETTINGS VERIFIED:", check.authenticated)
    print("CJ SANDBOX ACCOUNT:", check.sandbox if check.sandbox is not None else "NOT REPORTED")
    print("CJ REPORTED QPS:", check.qps_limit if check.qps_limit is not None else "NOT REPORTED")
    print("CJ ORDER / INVENTORY WRITES: 0 | SHOPIFY WRITES: 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
