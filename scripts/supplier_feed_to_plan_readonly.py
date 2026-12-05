"""V2.8D/1 — supplier JSON to V1 plan (read-only, never dispatches)."""
from __future__ import annotations

import argparse
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from supplier.lifecycle.feed_to_plan import build_supplier_feed_dry_run, FeedPlanError
from supplier.adapters.json_file_supplier import SupplierFeedError
from supplier.mapping.json_loader import SupplierMappingFeedError
from supplier.comparison.snapshot import SQLiteShopifyComparisonSnapshotAdapter, ShopifySnapshotError


@contextmanager
def readonly_database(path: Path):
    # Opens existing V1 SQLite in RO mode and never commits changes.
    if not path.is_file():
        raise FeedPlanError("V1 database is missing. Run the normal V1 sync first.")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        yield db
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only supplier feed lifecycle preview")
    parser.add_argument("--feed", default=str(ROOT / "supplier/samples/sample_supplier_feed.json"))
    parser.add_argument("--mappings", default=str(ROOT / "supplier/samples/sample_supplier_mappings.json"))
    parser.add_argument("--supplier", default="demo_supplier")
    parser.add_argument("--v1-db", default=str(ROOT / "data/shopify.db"))
    parser.add_argument("--max-age-hours", type=int, default=24)
    args = parser.parse_args(argv)
    print("SHOPIFY AUTOMATION LAB — V2.8D/1 SUPPLIER-DERIVED PLAN")
    print("SOURCE: JSON FILE, NOT AN AUTHENTICATED LIVE SUPPLIER API")
    print("MODE: V1 SQLITE READ ONLY | SHOPIFY NETWORK: 0 | SHOPIFY WRITES: 0")
    try:
        db_path = Path(args.v1_db)
        with readonly_database(db_path) as db:
            # Existing snapshot adapter accepts a factory, while this scope
            # guarantees the database is never opened read-write.
            @contextmanager
            def connection_factory():
                yield db
            snapshot = SQLiteShopifyComparisonSnapshotAdapter(connection_factory=connection_factory)
            report = build_supplier_feed_dry_run(
                feed_path=args.feed, mapping_path=args.mappings,
                supplier_code=args.supplier, snapshot_reader=snapshot.get_snapshot,
                max_age_hours=args.max_age_hours,
            )
    except (OSError, sqlite3.Error, SupplierFeedError, SupplierMappingFeedError,
            ShopifySnapshotError, FeedPlanError, ValueError) as exc:
        print("STATUS: BLOCKED — input, mapping, or V1 state could not be trusted")
        print("ERROR TYPE:", type(exc).__name__)
        print("EXECUTION ALLOWED: False | SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
        return 2
    print("STATUS:", report.status.value)
    print("REASON:", report.reason)
    print("FEED PRODUCT COUNT:", report.feed_products)
    print("ACTIVE MAPPINGS:", report.mapped_products)
    print("FEED SHA256:", report.feed_digest)
    print("MAPPING SHA256:", report.mapping_digest)
    if report.plan is not None and report.manifest is not None:
        print("PLAN SHA256:", report.plan.fingerprint)
        print("MANIFEST SHA256:", report.manifest.manifest_fingerprint)
        print("PLANNED CHANGES:", report.plan.planned_mutations)
        for item in report.plan.items:
            print(f"  {item.supplier_sku} -> {item.shopify_sku}: "
                  f"{item.current_inventory_quantity} -> {item.proposed_inventory_quantity} "
                  f"[{item.decision_status.value} / {item.decision_reason.value}]")
    print("EXECUTION ALLOWED: False | SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
    return 0 if report.plan is not None else 2


if __name__ == "__main__":
    raise SystemExit(main())
