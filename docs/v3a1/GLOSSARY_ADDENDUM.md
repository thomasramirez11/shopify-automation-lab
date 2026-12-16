# Engineering glossary — V3A.1 (addendum)

| Term | Definition | Project example and limitation |
|---|---|---|
| Opaque cursor | Provider-generated continuation token; the caller passes it back unchanged. | `after` receives `endCursor`; do not infer ordering or decode it. |
| Nested pagination | Independent traversal of a parent connection and each child connection. | Every fulfillment order has its own line-item cursor; completing groups does not complete lines. |
| Request budget | A fixed limit on the number of requests a workflow may attempt. | Three group pages and three line pages per group; prevents unbounded traversal, not a guarantee about API cost or latency. |
| Drift detection | Compare relevant observations made at different times to detect changes. | Recheck order headers and group timestamps; equality cannot establish atomicity. |
| Closure / nonlocal | A nested function can capture enclosing variables; `nonlocal` permits rebinding an enclosing function's variable. | The group-page fetcher retains the first order header for comparison; no shared global state. |
| Dataclass replacement | `dataclasses.replace` constructs a new instance with selected field values replaced. | Add validated lines to immutable group metadata; not deep copying arbitrary nested objects. |
| Referential integrity | Ensure a relationship references the intended entity. | Check each fulfillment group's `orderId` matches the selected test order; this is application validation, not a database foreign-key constraint. |
| Bounded completeness | A traversal finishes within declared bounds for the data the caller may observe. | `VISIBLE_SCOPE_ONLY` can never establish global coverage from pagination alone. |
