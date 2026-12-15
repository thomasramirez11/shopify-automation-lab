# V3 roadmap — Fulfillment Automation (proposed)

**Starting point:** final V2.9E laboratory acceptance at source commit `3a49687` (original functional baseline `a800177`); use the final reviewed V2 documentation commit/tag once created. This roadmap is a proposal to validate with the operator, not an implementation or authorization for external actions.

## Objective

Extend the single-store backend from monitoring and inventory planning into safe order fulfillment workflows. Learn how Shopify fulfillment orders, supplier ordering, shipment tracking and reconciliation relate to each other. Start with local/manual fulfillment and read-only eligibility; keep CJ fulfillment optional behind a provider adapter. A self-stocked merchant must not depend on CJ.

## Scope and non-goals

Prove one controlled fulfillment lifecycle in an isolated test environment. Preserve V1/V2 data and controls. Do not place paid supplier orders, transmit real customer addresses to a supplier, mark a real customer order fulfilled, charge money or send customer notifications without separate explicit approval and verified scope. Do not create production auto-fulfillment, multi-store SaaS, AI Product Hunter or dashboard in the initial V3 scope.

## Conceptual architecture

```mermaid
flowchart TD
  O[Shopify order and fulfillment-order reads] --> E[Eligibility / policy]
  E --> Q[Durable fulfillment intent]
  Q --> R[Dry-run request and operator review]
  R --> P{Fulfillment provider}
  P --> L[Local/manual adapter]
  P --> C[CJ adapter, initially mocked]
  L --> T[Tracking / fulfillment readback]
  C --> T
  T --> A[Reconciliation and audit]
```

Orders, fulfillment orders, line items, supplier variants, external orders, shipments and tracking numbers are distinct resources. Payment status and cancellation/refund state do not replace fulfillment eligibility. Confirm the actual current official API contracts, scopes and webhook requirements before implementing a provider. Do not assume GraphQL fields or CJ endpoints from V2.

## Accelerated development batches — proposed

Group related work in a single delivery, but retain the underlying checkpoints and test gates. Each batch has focused tests, a full regression and clean Git acceptance. Separate live authorization cannot be bundled into offline approval.

| Batch | Original checkpoints retained | Scope and exit criteria |
|---|---|---|
| V3A | V3.0–V3.2 | Verify release tag and 2,631 baseline cases (2,630 passes + expected skip); inspect order/schema/adapters; design then implement read-only Shopify fulfillment-order discovery and eligibility/routing. Validate identifiers, status, remaining quantities, access scopes and synthetic mixed/partial orders. No mutation or real customer data in fixtures. |
| V3B | V3.3 | Durable fulfillment intent, dry-run request and operator review. Stable IDs, transaction, uniqueness, immutable evidence; preparation is not dispatch consent. |
| V3C | V3.4 | Fake provider, durable claims and recovery. Test duplicate delivery, concurrency, ambiguous timeouts, cancellations and partial shipments; no real provider writes or blind replay. |
| V3D | V3.5–V3.6 | Supplier feasibility and optional controlled lab execution, separate gates. Verify allocation, routes, freight, costs, payment, data handling, cancellation and tracking contract. Require explicit operation-specific consent and budget before any live external effect; use sandbox/synthetic alternative if unavailable. |
| V3E | V3.7–V3.8 | Tracking, multi-package and partial fulfillment reconciliation, final regression, security/privacy review, operator runbook and release acceptance. |

These batches are tentative. Split high-risk or provider-dependent steps when required. V3 can remain simulated if live feasibility or authorization is unavailable. No V3 implementation is shipped with V2.

## Security and reliability requirements

Use least privilege; start read-only. Validate store, order, fulfillment-order, line item and destination/provider mapping. Use explicit consent and budget limits for any external effect. Protect personally identifying information with minimization, redaction, retention and access rules. For webhooks, verify signatures over raw request bytes using the official contract, deduplicate events and treat deliveries as potentially repeated/out of order. Use transactions for local claims, provider idempotency if supported, readback after ambiguous responses and no automatic duplicate order creation. Never claim exactly-once remote execution without proof. Keep operational records out of Git and test with fabricated customer data.

## Initial next action

Create a new development branch from the accepted V2 release reference, verify the baseline, and inspect current order-related files. Start with V3.0 architecture review within V3A; verify current source and official API contracts first, then implement only the read-only discovery and policy work when the reviewed architecture supports it. Do not generate a live fulfillment sender in V3A.

## Backlog classification

Current V3 candidate: status-aware draft alerts and synchronization history run linkage if necessary for safe fulfillment evidence; otherwise schedule separately. Future V4: AI anomaly review, supplier scoring and product discovery. Future V5: operator dashboard. Commercial multi-store, hosting, privacy/legal compliance, billing, supplier contracts and Shopify app distribution require separate research and acceptance.
