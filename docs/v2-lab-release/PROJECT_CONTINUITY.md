# Shopify Automation Lab — Project Continuity

**Baseline:** V2 original functional acceptance December 10, 2026 (America/Bogota); final V2.9E technical acceptance December 15, 2026.
**Verified source:** `3a49687` on `v2-supplier-sync`, pushed to origin with clean working tree.
**Release status:** technical acceptance GREEN; documentation commit and laboratory release tag not yet confirmed.
**Verified tests:** 2,630 passed, 1 expected Windows skip, no failures in 46.50 seconds; 2,631 collected cases.

## Mission and working principles

Build a modular Python backend for a single Shopify store, learn software engineering and cybersecurity through incremental development, and validate business utility before commercializing. Preserve V1 and V2 behavior. Accelerate by grouping two to four related objectives in a cohesive delivery when appropriate; internally test each objective, then run combined focused and full regressions. Preserve explicit stop points, Git checkpoints and independent authorization for external effects. Provide complete changed files, clear explanations and practical PowerShell instructions. Suggest useful innovations as current-stage improvements or future roadmap items, without feature creep.

## Version map

| Version | Scope | Status |
|---|---|---|
| V1 | Shopify core monitoring, SQLite, orders, margins, alerts and reports | Completed and tested |
| V2 | Supplier synchronization foundation, controlled laboratory mutation and reconciliation | Laboratory scope accepted, including V2.9 hardening |
| V3 | Fulfillment automation | Proposed; not started |
| V4 | AI-assisted product and business analysis, potential Product Hunter | Future |
| V5 | Management dashboard | Future |
| Commercial expansion | Multi-store, public Shopify app or SaaS | Separate future validation |

## Architecture and boundaries

```mermaid
flowchart TD
  S[Shopify Admin GraphQL reads] --> V1[V1 monitoring / main.py]
  V1 --> DB[(V1 SQLite snapshot and history)]
  CJ[CJ authenticated catalog, stock and shipping reads] --> POLICY[Warehouse eligibility and route review]
  DB --> MAP[Inactive test mapping / live identity review]
  MAP --> POLICY
  POLICY --> PLAN[Bounded laboratory rehearsal]
  PLAN --> PREP[Location pinning and local preparation consent]
  PREP --> SIM[Offline execution simulation]
  SIM --> GATE[Fresh review and separate execution consent]
  GATE --> JOURNAL[Durable dispatch claim]
  JOURNAL --> MUT[One scoped Shopify mutation]
  MUT --> OBS[Independent readback]
  OBS --> RECON[Reconciliation]
  DB --> RECON
```

V1 is responsible for store observation and its own SQLite persistence. It is not the CJ dispatch engine. V2 includes offline/file-feed and authenticated HTTPS adapters, supplier policy and mapping checks, inventory planning and separate controlled execution/recovery paths. The historical two-item synthetic mutation path is distinct from the pinned one-item CJ laboratory path. Do not weaken either path to support V3.

### Code navigation

The following paths are known from checkpoint packages and operator acceptance. Inspect actual source at the accepted commit before changing interfaces.

| Area | Entry point / modules |
|---|---|
| V1 | `main.py`, `shopify/client.py`, existing services and SQLite modules |
| Reporting | `services/report_service.py`, `report_profitability.py`, `report_health.py`, `report_operational.py`, `report_formatter.py` (under `services/`) |
| Presentation | `presentation/terminal_presenter.py`, `terminal_retrieval.py`, `terminal_alerts_financial.py`, `terminal_workflow_presenter.py` (under `presentation/`) |
| Release audits | `scripts/architecture_audit.py`, `scripts/code_health_audit.py`, `scripts/security_release_audit.py` |
| CJ authentication | `supplier/adapters/cj_auth.py`, `scripts/cj_auth_readonly.py` |
| Catalog / stock | `supplier/adapters/cj_catalog.py`, `scripts/cj_catalog_readonly.py` |
| Eligibility / shipping | `supplier/policies/cj_stock_eligibility.py`, `supplier/policies/cj_shipping_route.py` |
| Mapping / attestation | `supplier/mapping/cj_shopify_review.py`, `supplier/mapping/cj_test_attestation.py` |
| Linked supplier report | `supplier/lifecycle/cj_linked_readonly.py`, `scripts/cj_linked_supplier_report_readonly.py` |
| Bounded discovery and rehearsal | `supplier/lifecycle/cj_managed_discovery.py`, `supplier/lifecycle/cj_bounded_test_plan.py` |
| Location review | `supplier/lifecycle/cj_lab_location_review.py`, `scripts/cj_lab_location_review_readonly.py` |
| Preparation | `supplier/lifecycle/cj_lab_preparation.py`, `scripts/cj_lab_prepare_local.py` |
| Simulation | `supplier/lifecycle/cj_lab_simulated_execution.py`, `scripts/cj_lab_simulated_execution.py` |
| Live laboratory execution | `supplier/lifecycle/cj_lab_live_execution.py`, `scripts/cj_lab_live_execution.py` |
| Reconciliation | `supplier/lifecycle/cj_lab_reconciliation.py`, `scripts/cj_lab_reconcile_readonly.py` |
| Tests | `tests/`, `python -m pytest -q` |

## Data and security

Use a local virtual environment, `.env` for secrets, and dependency files from the actual checkout. Shopify API version used in the accepted live lab path: `2026-07`; verify API contracts against official documentation before future changes. `CJ_API_KEY` is local only. Never log access tokens, API keys, credentials or customer addresses. Keep `.env`, databases, sidecars and operational logs outside Git. Keep the repository private until a full secret/history and identifier review is performed.

Accepted evidence files on the operator's machine:
- `data/shopify.db` — V1 snapshot/history, last accepted run 81, change 21.
- `data/cj_test_mapping_attestations.db` — two inactive mappings.
- `data/cj_lab_preparation.db` — local preparation consent; not live consent.
- `data/cj_lab_simulation.db` — one fake effect, no live network calls.
- `data/cj_lab_live_execution.db` — durable live claim and acknowledgment.
- `data/cj_lab_reconciliation.db` — durable MATCH evidence.

There are also earlier V2 operational databases. Preserve all journals and their consistent backups; do not reset, delete or restore them to permit another dispatch. Use SQLite-aware backup procedures while no jobs are running. SHA-256 fingerprints and triggers are integrity aids, not cryptographic signatures or protection against a privileged local administrator. Historical evidence is not live authorization.

## V2.9 final baseline and security boundary

- Final metrics: 203 application modules / 36,112 physical lines; 90 scripts / 16,663 lines; 107 test files / 45,255 lines. 400 total files, 98,030 lines, 3,556 functions, 500 classes. Code-health scan uses Git-tracked Python paths and working-tree contents. 8 oversized modules, 136 long functions, 59 high-decision functions remain review signals, not proven defects.
- The Shopify client now validates canonical hostnames, disables automatic redirects/retries and environment inheritance, verifies TLS and sanitizes selected errors. It is not a mutation authorization firewall. CJ and HTTPS adapters harden internally created sessions; injected sessions remain a trust boundary. Verify actual source before reuse.
- Final read-only smoke test: 2026-12-15 23:37:26.252155 UTC, MATCH / NOT WRITTEN, no new reconciliation insert; historical MATCH preserved. This was not a new CJ stock observation or a fresh six-item discovery.
- `pip check` passed and path hygiene reported zero findings. Neither is a dependency vulnerability scan or secret-content/history scan. Prior archive may have contained real credentials; their rotation is not evidenced by final logs. Verify/rotate locally if necessary.
- Keep V2 evidence and restrictive mutation policies unchanged. Do not expose pinned lab identities or logs in public portfolio materials.

## Accepted laboratory scenario

CJ-managed US stock was observed at 25; policy preview was 23; laboratory cap was five. A non-selling Shopify draft changed from zero to five with one acknowledged transport invocation, atomic baseline comparison and an idempotency key. Independent recovery observed five, and V1 run 81 recorded change 21, 0 → 5. The separate reconciliation record was persisted and inspected. The factory-only cap produced no hypothetical target. Final discovery verified all six expected inventory levels; no additional mutations occurred. Both write switches remain disabled, mappings inactive and commercial inventory authority unverified.

## Known limitations and backlog

- No commercial inventory allocation/ownership or supplier source freshness established; API retrieval time is not source-data time. Route listing is not a quote or guarantee. Do not sell the test draft.
- One pinned live supplier-derived laboratory operation is not unattended multi-product commercial synchronization. Do not generalize hard-coded lab identities into arbitrary mutation authority.
- Local journal deletion/restoration can undermine replay protection; stronger access control, backup policy and tamper-evident audit design are future work.
- Reconciliation correlates observed state and receipts; absolute mutation attribution is not proven.
- V1 history uses time-window correlation rather than a direct run foreign key. Latest-run requirements can block a fresh historical reconciliation after future runs; retain the saved record, do not rewrite evidence to force a match.
- Non-selling drafts still contribute to actionable low-stock alerts and store-health summaries; improve status-aware reporting with regression tests.
- Supplier discovery: exact-SKU lookup, warehouse-first search and sanitized error categories are useful improvements, not completed features.
- Full secret scanning, penetration testing, multi-tenant authorization, deployment monitoring, and production incident procedures remain outstanding.

## Resume rules

Start V3 on a fresh branch from the reviewed/tagged V2 baseline, not from an unverified archive. Inspect existing order, persistence and alert interfaces before coding. Use a separate fulfillment test fixture; no live shipment, supplier order or payment is authorized by V2. See `V3_ROADMAP.md`, `V2_FINAL_ACCEPTANCE.md` and `ENGINEERING_GLOSSARY.md` in this directory. The private handoff prompt contains exact operational references; keep it outside Git.
