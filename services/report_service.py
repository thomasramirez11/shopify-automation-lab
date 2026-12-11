from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from repositories.alert_repository import AlertRepository
from repositories.order_repository import OrderRepository
from repositories.product_repository import ProductRepository
from repositories.profit_snapshot_repository import (
    ProfitSnapshotRepository,
)
from repositories.sync_run_repository import SyncRunRepository


from services.report_profitability import build_profitability_summary
from services.report_health import build_health_summary
from services.report_operational import (
    build_alert_summary,
    build_inventory_summary,
    build_recent_changes_summary,
    build_sync_summary,
)


class ReportService:
    """
    Builds structured store-health reporting data.

    This service does not print reports and does not
    write directly to SQLite.

    Repositories provide the stored data.
    ReportService combines and summarizes that data.
    """

    MONEY_QUANTIZER = Decimal("0.01")

    def __init__(
        self,
        *,
        product_repository: ProductRepository,
        order_repository: OrderRepository,
        alert_repository: AlertRepository,
        sync_run_repository: SyncRunRepository,
        profit_snapshot_repository: ProfitSnapshotRepository,
        low_inventory_threshold: int,
        report_timezone: str = "America/Bogota",
        recent_change_limit: int = 10,
    ):
        if isinstance(
            low_inventory_threshold,
            bool,
        ) or not isinstance(
            low_inventory_threshold,
            int,
        ):
            raise ValueError(
                "low_inventory_threshold must "
                "be an integer."
            )

        if low_inventory_threshold < 0:
            raise ValueError(
                "low_inventory_threshold "
                "cannot be negative."
            )

        if isinstance(
            recent_change_limit,
            bool,
        ) or not isinstance(
            recent_change_limit,
            int,
        ):
            raise ValueError(
                "recent_change_limit must "
                "be an integer."
            )

        if recent_change_limit <= 0:
            raise ValueError(
                "recent_change_limit must "
                "be greater than zero."
            )

        try:
            timezone_info = ZoneInfo(
                report_timezone
            )
        except ZoneInfoNotFoundError as exc:
            raise ValueError(
                "report_timezone must be a "
                "valid IANA timezone name."
            ) from exc

        self.product_repository = (
            product_repository
        )

        self.order_repository = (
            order_repository
        )

        self.alert_repository = (
            alert_repository
        )

        self.sync_run_repository = (
            sync_run_repository
        )

        self.profit_snapshot_repository = (
            profit_snapshot_repository
        )

        self.low_inventory_threshold = (
            low_inventory_threshold
        )

        self.report_timezone_name = (
            report_timezone
        )

        self.report_timezone = (
            timezone_info
        )

        self.recent_change_limit = (
            recent_change_limit
        )

    def generate_store_health_snapshot(
        self,
        *,
        now_utc: datetime | None = None,
    ) -> dict:
        """
        Build the current V1 store-health snapshot.

        now_utc is optional.

        Normally the current UTC time is used.

        Allowing a timestamp to be supplied also makes
        time-based reporting logic easier to test later.
        """

        current_utc = (
            self._normalize_now_utc(
                now_utc
            )
        )

        current_local = (
            current_utc.astimezone(
                self.report_timezone
            )
        )

        products = (
            self.product_repository
            .get_all_products()
        )

        variants = (
            self.product_repository
            .get_all_variants()
        )

        recent_variant_changes = (
            self.product_repository
            .get_recent_variant_changes(
                limit=self.recent_change_limit
            )
        )

        orders = (
            self.order_repository
            .get_all_orders()
        )

        orders_today = (
            self._filter_orders_for_local_date(
                orders=orders,
                local_date=current_local.date(),
            )
        )

        profit_snapshots = (
            self.profit_snapshot_repository
            .get_all_snapshots()
        )

        today_order_ids = {
            order["shopify_order_id"]
            for order in orders_today
        }

        today_profit_snapshots = [
            snapshot
            for snapshot in profit_snapshots
            if snapshot["shopify_order_id"]
            in today_order_ids
        ]

        open_alerts = (
            self.alert_repository
            .get_open_alerts()
        )

        recent_sync_runs = (
            self.sync_run_repository
            .get_recent_runs(
                limit=5
            )
        )

        store_summary = (
            self._build_store_summary(
                products=products,
                variants=variants,
            )
        )

        order_summary = (
            self._build_order_summary(
                orders=orders,
                orders_today=orders_today,
            )
        )

        profitability_summary = (
            self._build_profitability_summary(
                orders=orders,
                snapshots=profit_snapshots,
            )
        )

        today_summary = (
            self._build_daily_performance_summary(
                local_date=current_local.date(),
                orders=orders_today,
                snapshots=today_profit_snapshots,
            )
        )

        inventory_summary = (
            self._build_inventory_summary(
                variants=variants
            )
        )

        recent_changes_summary = (
            self._build_recent_changes_summary(
                changes=recent_variant_changes
            )
        )

        alert_summary = (
            self._build_alert_summary(
                open_alerts=open_alerts
            )
        )

        sync_summary = (
            self._build_sync_summary(
                recent_sync_runs=recent_sync_runs
            )
        )

        health_summary = (
            self._build_health_summary(
                inventory_summary=inventory_summary,
                profitability_summary=(
                    profitability_summary
                ),
                alert_summary=alert_summary,
                sync_summary=sync_summary,
                open_alerts=open_alerts,
            )
        )

        return {
            "generated_at_utc":
                current_utc.isoformat(),

            "report_context": {
                "timezone":
                    self.report_timezone_name,

                "local_date":
                    current_local
                    .date()
                    .isoformat(),
            },

            "health":
                health_summary,

            "store":
                store_summary,

            "orders":
                order_summary,

            "profitability":
                profitability_summary,

            "today":
                today_summary,

            "inventory":
                inventory_summary,

            "recent_changes":
                recent_changes_summary,

            "alerts":
                alert_summary,

            "sync_health":
                sync_summary,
        }

    def _build_store_summary(
        self,
        *,
        products: list,
        variants: list,
    ) -> dict:
        """
        Summarize currently monitored Shopify data.
        """

        return {
            "products_monitored":
                len(products),

            "variants_monitored":
                len(variants),
        }

    def _build_order_summary(
        self,
        *,
        orders: list,
        orders_today: list,
    ) -> dict:
        """
        Summarize stored order activity.

        orders_today is already filtered using the
        configured report timezone.
        """

        latest_order = (
            orders[0]
            if orders
            else None
        )

        return {
            "total_orders":
                len(orders),

            "total_line_items":
                self.order_repository
                .count_line_items(),

            "orders_today":
                len(orders_today),

            "latest_order_name":
                (
                    latest_order[
                        "order_name"
                    ]
                    if latest_order
                    else None
                ),

            "latest_order_created_at":
                (
                    latest_order[
                        "created_at"
                    ]
                    if latest_order
                    else None
                ),
        }

    def _filter_orders_for_local_date(
        self,
        *,
        orders: list,
        local_date,
    ) -> list:
        """
        Return orders whose Shopify creation timestamp
        belongs to one calendar date in the configured
        report timezone.
        """

        matching_orders = []

        for order in orders:
            created_at = (
                order.get("created_at")
            )

            if not created_at:
                continue

            created_utc = (
                self._parse_shopify_datetime(
                    created_at
                )
            )

            created_local = (
                created_utc.astimezone(
                    self.report_timezone
                )
            )

            if (
                created_local.date()
                == local_date
            ):
                matching_orders.append(
                    order
                )

        return matching_orders

    def _build_daily_performance_summary(
        self,
        *,
        local_date,
        orders: list,
        snapshots: list,
    ) -> dict:
        """
        Summarize financial performance for one
        local business date.

        Order created_at decides which business day
        receives the sale.

        Snapshot calculated_at is intentionally not
        used for daily attribution.
        """

        financial_summary = (
            self._build_profitability_summary(
                orders=orders,
                snapshots=snapshots,
            )
        )

        return {
            "local_date":
                local_date.isoformat(),

            "orders":
                len(orders),

            "orders_financially_complete":
                financial_summary[
                    "orders_financially_complete"
                ],

            "orders_financially_incomplete":
                financial_summary[
                    "orders_financially_incomplete"
                ],

            "profit_snapshots":
                financial_summary[
                    "profit_snapshots"
                ],

            "currency_count":
                financial_summary[
                    "currency_count"
                ],

            "currency_codes":
                financial_summary[
                    "currency_codes"
                ],

            "single_currency_code":
                financial_summary[
                    "single_currency_code"
                ],

            "merchandise_revenue":
                financial_summary[
                    "merchandise_revenue"
                ],

            "product_cost":
                financial_summary[
                    "product_cost"
                ],

            "estimated_gross_profit":
                financial_summary[
                    "estimated_gross_profit"
                ],

            "gross_margin_percent":
                financial_summary[
                    "gross_margin_percent"
                ],

            "by_currency":
                financial_summary[
                    "by_currency"
                ],
        }

    def _build_profitability_summary(
        self,
        *,
        orders: list,
        snapshots: list,
    ) -> dict:
        """Delegate currency-safe financial reporting to a focused module."""
        return build_profitability_summary(
            orders=orders,
            snapshots=snapshots,
            get_line_items=lambda order_id: self.order_repository.get_line_items_for_order(order_id),
            to_decimal=self._to_decimal,
            money_text=self._money_text,
            money_quantizer=self.MONEY_QUANTIZER,
        )

    def _build_inventory_summary(self, *, variants: list) -> dict:
        """Delegate operational reporting to a focused helper."""
        return build_inventory_summary(
            variants=variants, low_inventory_threshold=self.low_inventory_threshold,
        )

    def _build_recent_changes_summary(self, *, changes: list) -> dict:
        """Delegate operational reporting to a focused helper."""
        return build_recent_changes_summary(
            changes=changes, recent_change_limit=self.recent_change_limit,
        )

    def _build_alert_summary(self, *, open_alerts: list) -> dict:
        """Delegate operational reporting to a focused helper."""
        return build_alert_summary(open_alerts=open_alerts)

    def _build_sync_summary(self, *, recent_sync_runs: list) -> dict:
        """Delegate operational reporting to a focused helper."""
        return build_sync_summary(recent_sync_runs=recent_sync_runs)

    def _build_health_summary(
        self,
        *,
        inventory_summary: dict,
        profitability_summary: dict,
        alert_summary: dict,
        sync_summary: dict,
        open_alerts: list,
    ) -> dict:
        """Delegate rule-based health evaluation without changing its contract."""
        return build_health_summary(
            inventory_summary=inventory_summary,
            profitability_summary=profitability_summary,
            alert_summary=alert_summary,
            sync_summary=sync_summary,
            open_alerts=open_alerts,
        )

    def _parse_shopify_datetime(
        self,
        value: str,
    ) -> datetime:
        """
        Convert a stored Shopify ISO-8601 timestamp
        into an aware Python datetime.

        Shopify commonly uses timestamps ending in Z,
        which represents UTC.
        """

        normalized_value = (
            value.replace(
                "Z",
                "+00:00",
            )
        )

        parsed = datetime.fromisoformat(
            normalized_value
        )

        if parsed.tzinfo is None:
            parsed = parsed.replace(
                tzinfo=timezone.utc
            )

        return parsed.astimezone(
            timezone.utc
        )

    def _normalize_now_utc(
        self,
        value: datetime | None,
    ) -> datetime:
        """
        Return an aware UTC datetime.

        If no timestamp is supplied, use now.
        """

        if value is None:
            return (
                datetime.now(
                    timezone.utc
                )
                .replace(
                    microsecond=0
                )
            )

        if not isinstance(
            value,
            datetime,
        ):
            raise ValueError(
                "now_utc must be a datetime "
                "or None."
            )

        if value.tzinfo is None:
            raise ValueError(
                "now_utc must include "
                "timezone information."
            )

        return (
            value.astimezone(
                timezone.utc
            )
            .replace(
                microsecond=0
            )
        )

    def _to_decimal(
        self,
        value,
        *,
        field_name: str,
    ) -> Decimal:
        """
        Safely convert stored financial text
        into Decimal.
        """

        try:
            return Decimal(str(value))
        except (
            InvalidOperation,
            TypeError,
            ValueError,
        ) as exc:
            raise ValueError(
                f"{field_name} must be a "
                "valid decimal value."
            ) from exc

    def _money_text(
        self,
        value: Decimal,
    ) -> str:
        """
        Return a two-decimal-place financial string.
        """

        return format(
            value.quantize(
                self.MONEY_QUANTIZER,
                rounding=ROUND_HALF_UP,
            ),
            ".2f",
        )
