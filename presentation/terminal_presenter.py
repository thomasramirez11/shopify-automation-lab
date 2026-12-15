from __future__ import annotations

# Keep the original public import paths available for existing callers.
from presentation.terminal_retrieval import (
    show_order_retrieval_result,
    show_order_retrieval_started,
    show_product_retrieval_result,
    show_product_retrieval_started,
)
from presentation.terminal_alerts_financial import (
    show_active_low_inventory_alert,
    show_alert_database_status,
    show_financial_analysis_started,
    show_financial_processing_count,
    show_financial_results,
    show_financial_snapshot_status,
    show_low_inventory_processing_started,
    show_low_inventory_summary,
    show_missing_cost_alert_summary,
    show_new_order_alert_created,
    show_new_order_alert_processing_started,
    show_new_order_alert_summary,
    show_new_order_detection,
    show_resolved_low_inventory_alert,
)


def show_application_banner() -> None:
    """
    Display the application banner.
    """

    print("Shopify Automation Lab")
    print("----------------------")


def show_sync_run_started(
    sync_run_id: int,
) -> None:
    """
    Display the newly created synchronization audit ID.
    """

    print(
        f"Sync run started: #{sync_run_id}"
    )
    print()


def show_shopify_authentication_started() -> None:
    """
    Display the start of Shopify authentication.
    """

    print("Authenticating with Shopify...")


def show_shopify_authentication_success() -> None:
    """
    Display successful Shopify authentication.
    """

    print("Authentication successful!")
    print()


def show_product_persistence_started() -> None:
    """
    Display the start of product persistence.
    """

    print("Saving products to SQLite...")


def show_product_persistence_success() -> None:
    """
    Display successful product persistence.
    """

    print("Products saved successfully!")
    print()


def show_order_persistence_started() -> None:
    """
    Display the start of order persistence.
    """

    print("Saving orders to SQLite...")


def show_order_persistence_success() -> None:
    """
    Display successful order persistence.
    """

    print("Orders saved successfully!")
    print()


def show_product_database_verification(
    *,
    shopify_products: int,
    database_products: int,
    shopify_variants: int,
    database_variants: int,
) -> None:
    """
    Display product/variant count verification data.
    """

    print("Product database verification")
    print("-----------------------------")

    print(
        f"Shopify products: {shopify_products}"
    )

    print(
        f"Database products: {database_products}"
    )

    print(
        f"Shopify variants: {shopify_variants}"
    )

    print(
        f"Database variants: {database_variants}"
    )

    print()


def show_product_database_verification_success() -> None:
    """
    Display successful Shopify-to-SQLite product verification.
    """

    print("=" * 50)

    print(
        "Shopify -> SQLite product "
        "persistence test: SUCCESS"
    )

    print()


def show_order_database_verification(
    *,
    shopify_orders: int,
    database_orders: int,
    shopify_line_items: int,
    database_line_items: int,
) -> None:
    """
    Display order/line-item count verification data.
    """

    print("Order database verification")
    print("---------------------------")

    print(
        f"Shopify orders: {shopify_orders}"
    )

    print(
        f"Database orders: {database_orders}"
    )

    print(
        "Shopify line items: "
        f"{shopify_line_items}"
    )

    print(
        "Database line items: "
        f"{database_line_items}"
    )

    print()


def show_order_database_verification_success() -> None:
    """
    Display successful Shopify-to-SQLite order verification.
    """

    print("=" * 50)

    print(
        "Shopify -> SQLite order "
        "persistence test: SUCCESS"
    )


def show_sync_audit(
    completed_sync_run: dict,
) -> None:
    """
    Display one completed synchronization audit record.
    """

    print()
    print("Synchronization audit")
    print("---------------------")

    print(
        f"Run ID: {completed_sync_run['id']}"
    )

    print(
        f"Started: "
        f"{completed_sync_run['started_at']}"
    )

    print(
        f"Completed: "
        f"{completed_sync_run['completed_at']}"
    )

    print(
        f"Status: "
        f"{completed_sync_run['status']}"
    )

    print(
        "Products seen: "
        f"{completed_sync_run['products_seen']}"
    )

    print(
        "Variants seen: "
        f"{completed_sync_run['variants_seen']}"
    )


def show_recent_sync_runs(
    recent_runs: list[dict],
) -> None:
    """
    Display recent synchronization history.
    """

    print()
    print("Recent synchronization runs")
    print("---------------------------")

    for run in recent_runs:
        print(
            f"Run #{run['id']} | "
            f"{run['status']} | "
            f"Products: {run['products_seen']} | "
            f"Variants: {run['variants_seen']}"
        )


def show_daily_report_success(
    daily_report_result: dict,
) -> None:
    """
    Display the formatted daily report and stored snapshot ID.
    """

    print()

    print(
        daily_report_result[
            "formatted_report"
        ]
    )

    print()

    print(
        "Daily report snapshot stored: "
        f"#{daily_report_result['report_id']}"
    )

    print()


def show_daily_report_failure() -> None:
    """
    Display isolated daily-report failure information.
    """

    print()
    print("Daily report generation failed.")

    print(
        "Synchronization remains successful; "
        "review the application log for details."
    )

    print()


def show_sync_failure(
    *,
    sync_run_id: int | None,
    error_message: str,
    sync_run_marked_failed: bool,
    failure_alert: dict | None,
) -> None:
    """
    Display synchronization failure state without performing
    audit or alert persistence.

    Failure recovery remains in main.py; this function only renders
    the already-computed outcome.
    """

    print()
    print("Synchronization audit")
    print("---------------------")

    print(
        "Run ID: "
        f"{sync_run_id if sync_run_id is not None else 'N/A'}"
    )

    print("Status: failed")

    print(
        f"Error: {error_message}"
    )

    if sync_run_id is not None:
        print(
            "Audit marked failed: "
            f"{'yes' if sync_run_marked_failed else 'no'}"
        )

    if failure_alert is not None:
        print()
        print("Synchronization failure alert")
        print("-----------------------------")

        print(
            f"Alert ID: {failure_alert['id']}"
        )

        print(
            f"Type: {failure_alert['alert_type']}"
        )

        print(
            f"Severity: {failure_alert['severity']}"
        )

        print(
            f"Status: {failure_alert['status']}"
        )

