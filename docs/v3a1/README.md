# V3A.1 — Bounded cursor traversal and discovery drift checks

Baseline: operator-accepted V3A commit `65b5d1a1031b80446099dbf17046880109f4c2f6`. Local source review reconstructed from the previously supplied V2 Git archive and exact V3A ZIP, not a new clone from the private remote. Operator output establishes the accepted commit. The package is additive and retains the original bounded reader, models and policies unchanged.

## Scope

- `shopify/queries/fulfillment_paged.py`: fixed GraphQL 2026-07 group-page, line-page and final order-header read queries. No customer contact/address selections.
- `shopify/fulfillment_paged.py`: new `PagedShopifyFulfillmentReader`, using the accepted reader's identity/scope checks and validation helpers within the same adapter layer. Traverses up to 3 pages of 5 groups and up to 3 pages of 20 lines per group (15 visible groups, 60 lines/group, 900 lines maximum). At most 52 GraphQL calls: 2 identity checks, 1 initial test gate, 3 group pages, 45 line pages, 1 final order header. No automatic retry. These are laboratory limits, not Shopify global limits or live request-cost guarantees.
- Rejects repeated/malformed cursors, oversized or inconsistent pages, duplicate group/line IDs, mismatched parent order, invalid timestamp, detectable group metadata/update timestamp drift and order-header changes. Rechecks required scopes and identity after traversal. Cursors are opaque and never logged. Strict cursor validation is an application policy; incompatible provider cursors block rather than silently truncate.
- `scripts/fulfillment_paged_demo.py`: synthetic 2 group pages and 2 line pages in one group. 2 groups, 3 lines; local candidate remaining 3, supplier blocked remaining 1; 9 fake calls, no execution authorization, real API calls or SQLite writes.
- `tests/test_fulfillment_paged.py`: 49 focused cases, including malformed input, bounded traversal, scope failure, cross-order association, and drift.

## Security boundaries and limitations

No live client construction, no credentials or operational DB access, no new Shopify scopes, no CJ calls, no mutations, payment, notifications, or supplier ordering. The user must not run V2 live commands. The reader accepts the same trusted general transport interface as V3A, not a sandbox. `VISIBLE_SCOPE_ONLY` remains the coverage label: missing scopes and asynchronous Shopify routing can hide work. Scope checks verify required permissions, not equality of all granted scopes. Order-header and group timestamp/metadata checks are best-effort drift detection, not an atomic snapshot; group changes after its last read, or changes not reflected in queried fields, can escape detection. No proof of inventory allocation, payment settlement, complete global coverage or execution authorization. Real query cost, schema and permission compatibility remain untested. No live test order creation or discovery is authorized by this package. The existing reader's private helpers are reused deliberately; this creates internal adapter-layer coupling, covered by regression tests.

## Official documentation consulted

- https://shopify.dev/docs/api/admin-graphql/2026-07/objects/Order
- https://shopify.dev/docs/api/admin-graphql/2026-07/objects/FulfillmentOrder
- https://shopify.dev/docs/api/admin-graphql/2026-07/queries/fulfillmentOrder
- https://shopify.dev/docs/api/admin-graphql/2026-07/objects/FulfillmentOrderLineItem
- https://shopify.dev/docs/api/usage/pagination-graphql

## Acceptance

Use the accepted branch, clean working tree and exact baseline commit. Verify the ZIP fingerprint supplied with the package; verify all six payload hashes and the manifest separately, before copying. Do not overwrite any existing files. On a credential-free isolated source copy with outbound network unavailable, run `python -m scripts.fulfillment_paged_demo`, `python -m pytest -q tests/test_fulfillment_v3a.py tests/test_fulfillment_paged.py`, and `python -m pytest -q -rs`. Expected 117 focused passed; 2,748 total (Windows: 2,747 passed, expected symlink skip; Linux: 2,748 passed). Run the architecture audit and path hygiene audit after explicit staging and review. No commit/push until operator evidence is reviewed. Keep the private origin and preserve V2 evidence.

Independent checks: Linux Python 3.13.5, pytest 9.0.2; 49 new tests passed; 2,748 full passed in 16.93s, with dummy credentials and Python socket/DNS audit hook (not an OS sandbox), reconstructed isolated source, clean architecture audit and zero Git path findings. No remote calls performed; no content/history secret or vulnerability scan claimed. Windows wrapper instructions not independently executed on Windows. The package does not advance V3B or implement any live smoke test.
