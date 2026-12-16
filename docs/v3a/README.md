# V3A — bounded fulfillment discovery and review policy

## Status and baseline

Candidate package, not a release or authorization. Reviewed source archive contains 400 original Python files; Git archive comment identifies `a94c7eb2184d82ed7b409cc1113e28cb59250d34` (V2 release). This metadata is not a cryptographic verification of archive contents against the remote repository. Operator's local Git output established the release parent and branch. Original source files are unchanged in this additive package.

## Architecture and scope

- `shopify/queries/fulfillment_readonly.py`: three fixed version-2026-07 read operations, no address/customer selections.
- `shopify/fulfillment_readonly.py`: adapter for the existing `ShopifyClient.graphql(query, variables)` interface. No configuration loading or real client construction. Validates expected domain/version, shop GID, explicit scopes, selected test order, quantity types, resource identities and connection completeness. Rejects invalid input and sanitizes transport errors. The injected transport is trusted, not a sandbox; `ShopifyClient` remains a general GraphQL client.
- `fulfillment/models.py`: immutable normalized observations and decisions. These objects are internal, not a signature or proof of evidence. Use the reader for untrusted API responses.
- `fulfillment/routing.py`: explicit location/variant/inventory-item triples; default no routes. Explicit supplier-variant denylist; supplier execution always unavailable. No import of V2 mappings or registry. No real route configuration provided; V2 laboratory mappings remain inactive.
- `fulfillment/eligibility.py`: evaluates outstanding units per fulfillment order. A local review candidate is not a shipment recommendation or execution authority. Requires active non-fulfillment-service location, matching explicit route, test order, paid/fully paid, open, unsubmitted, shipping delivery, required action, no holds, not cancelled. Unknown/mixed routes require review; explicit supplier routes block the whole group. No remaining units yields no action for that group only. Closed with positive remainder requires review. Empty visible groups/lines are incomplete.
- `scripts/fulfillment_demo.py`: only synthetic transport and IDs. No network, database, or real order. No live CLI provided.
- `tests/test_fulfillment_v3a.py`: synthetic focused tests.

## Deliberate limits / security boundary

One selected test order, at most 10 visible fulfillment orders and 20 lines per group. If either connection has another page, reject the entire observation; full cursor traversal is not implemented. Scope visibility and routing latency can hide other fulfillment work: `VISIBLE_SCOPE_ONLY` is not complete-order coverage. A missing order or inaccessible scope blocks discovery. Identity and order reads are separate, not an atomic snapshot. No claim about actual merchant stock, refunds/disputes beyond queried payment state, current allocation, execution permissions, live query costs or shipping feasibility. A later reviewed read-only smoke test with an explicitly selected synthetic test order is needed before live discovery acceptance; do not perform it in this checkpoint. No order creation, payment, fulfillment mutation, webhooks, notifications, or database migrations. No runtime authorization is inferred from a decision or historical lab evidence. No live switches added.

Required explicit read scopes: `read_orders`, `read_merchant_managed_fulfillment_orders`, `read_products`, and either `read_locations` or `read_inventory`. The latter are for nested location/product access. Do not add write scopes. Some installations may represent implied read access differently; refusal is intentional pending verified contract. Actual grants have not been inspected. Do not change app permissions now.

Official contracts reviewed (December 15, 2026):
- https://shopify.dev/docs/api/admin-graphql/2026-07/objects/Order
- https://shopify.dev/docs/api/admin-graphql/2026-07/objects/FulfillmentOrder
- https://shopify.dev/docs/api/admin-graphql/2026-07/objects/FulfillmentOrderLineItem
- https://shopify.dev/docs/api/admin-graphql/2026-07/objects/FulfillmentOrderAssignedLocation
- https://shopify.dev/docs/api/admin-graphql/2026-07/enums/FulfillmentOrderAction
- https://shopify.dev/docs/api/admin-graphql/2026-07/enums/FulfillmentOrderRequestStatus
- https://shopify.dev/docs/api/admin-graphql/2026-07/enums/DeliveryMethodType
- https://shopify.dev/docs/api/admin-graphql/2026-07/queries/currentAppInstallation
- https://shopify.dev/docs/api/admin-graphql/2026-07/objects/ProductVariant
- https://shopify.dev/docs/api/admin-graphql/2026-07/objects/Location
- https://developers.cjdropshipping.com/en/api/start/Orders-Synchronization-Processing.html (future feasibility only)

## Acceptance

Run `python -m scripts.fulfillment_demo` and `python -m pytest -q tests/test_fulfillment_v3a.py` in a clean, credential-free source copy with network unavailable. Demo: `VISIBLE_SCOPE_ONLY`, `LOCAL_REVIEW_CANDIDATE | REMAINING: 2`, `BLOCKED | REMAINING: 1`, 3 fake reads, execution authorized false, 0 real API calls and SQLite writes. Focused: 68 passed. Combined: 2,699 collected; expected Windows result 2,698 passed and one platform-dependent skip (or all 2,699 pass if symlinks work). `python scripts/architecture_audit.py`, `python scripts/security_release_audit.py` (after new files staged; path hygiene only). Do not run `main.py` or operational commands.

Independent checks in Linux Python 3.13.5, pytest 9.0.2, requests 2.32.5, python-dotenv 1.2.2, tzdata 2026.2 (not exact locked versions): baseline 2,631 passed, focused 68 passed, combined 2,699 passed in 14.47s; zero architecture warnings, cycles or parse errors; zero path hygiene findings. Baseline initially failed one existing V2 CLI test with a generic hostname, then passed with the expected pinned laboratory hostname and dummy credentials. No V2 code/test modified. Used a fresh extracted source tree, dummy credentials, and Python audit hook to deny ordinary network/DNS calls; not an OS sandbox. User's Windows full regression and staged audit still pending. No live calls performed. No content/history secret scan, dependency vulnerability scan, or production certification claimed.

Stop here after operator acceptance. V3A offline feature candidate only; full cursor traversal and any separately authorized live discovery remain review items before durable fulfillment intent. Preserve all V2 journals and the V2 release tag.
