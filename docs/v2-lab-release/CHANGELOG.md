# Shopify Automation Lab — V1/V2 milestone changelog

This is a curated milestone summary, not a replacement for `git log` or an exhaustive list of commits. The latest accepted source is `3a49687` (2026-12-15). Entries below reflect completed checkpoint evidence or earlier project records; counts are regression suite totals, not production coverage metrics.

## V2.9E — final technical laboratory acceptance (2026-12-15)

- All nine planned release gates passed: 8/8 security source fingerprints, committed/pushed source, dependency compatibility, Git path hygiene, full regression, architecture audit, historical reconciliation, fresh readback, and clean synchronized working tree.
- Final source commit `3a49687` on `v2-supplier-sync`; 2,630 passed, 1 skipped, no failures in 46.50 seconds on Windows. Fresh readback MATCH at 2026-12-15 23:37:26.252155 UTC, NOT WRITTEN, zero reconciliation inserts; historical durable record remains unchanged.
- 400 tracked Python files, 98,030 physical lines (36,112 application; 16,663 scripts; 45,255 tests), 3,556 functions, 500 classes. Zero warnings, cycles, parse/read errors or missing/unsafe paths in the applicable audits.
- Documentation commit and annotated tag `v2.0.0-lab` are the remaining administrative steps; this is not commercial approval.

## V2.9D — transport and repository security (2026-12-15)

- D/1: hardened Shopify transport, canonical hostname checks, explicit TLS, no automatic redirect or retry, no environment proxy inheritance, sanitized errors and response checks. Commit `d88f85d`; 53 new tests, 2,599 collected.
- D/2–D/3: strengthened CJ and HTTPS supplier adapters, `.gitignore`, and Git path hygiene audit. Selected authorization, recovery and integrity paths reviewed and regression-tested without rewriting the existing execution journals. Commit `3a49687`; 32 new tests, 2,631 collected; 478 focused passed. Path hygiene is not a content/history scan.

## V2.9A–C — maintainability refactors (December 2026)

- A: static code-health audit and tests (`5ed16be`); advisory thresholds rather than quality scores.
- B: extracted profitability, store health and operational report calculations; simplified snapshot orchestration. Service 1,342 → 593 lines. Commits `78541a2`, `c878504`, corrective follow-up `4170564`, `34f474c`. The corrective follow-up added the missing operational module and its tests; do not use the incomplete intermediate commit as a release baseline.
- C: terminal retrieval and alert/financial display extraction, report formatter simplification. Presenter 1,059 → 355; formatter 680 → 284. Commits `f9fbbfd`, `9b57c27`, `1681096`. Final refactor baseline 2,546 collected cases.
- Added 151 characterization cases across B/C and 12 audit cases. Covered observable outputs and failures preserved; not a proof for all inputs. Final net application reduction after security hardening: 1,288 lines, 8 vs 10 flagged modules.

## V2 laboratory acceptance — 2026-12-10 America/Bogota (2026-12-11 UTC)

- Final offline evidence inspection and fresh reconciliation MATCH; six expected Shopify inventory levels verified, no additional Shopify writes.
- Final Windows regression: 2,383 passed in 58.33 seconds.
- Source commit `a800177`, nine new execution/reconciliation files, 1,607 insertions; pushed on `v2-supplier-sync` with clean working tree.
- Live-write switches removed and absent from `.env`; seven checked local sensitive files ignored, only `.env.example` returned by tracked sensitive-filename query.
- Original functional laboratory acceptance complete; later V2.9 hardening and final acceptance are recorded above.

## V2.8D/19 — durable laboratory reconciliation (2026-12-06 UTC)

- Correlates original acknowledged live receipt, exact location readback and V1 run/history transition; creates separate immutable-by-application MATCH record.
- V1 run 81 captured change 21, zero to five; durable record verified offline; 2,383 tests (219 focused).
- No mutation dispatch capability in the reconciliation module.

## V2.8D/18A–C — offline and controlled live execution (2026-12-06 UTC)

- D18A: SQLite fake provider; durable dispatch claim, conditional update, simulated crash/recovery and replay protection; 2,295 tests (131 focused combined).
- D18B: pinned one-item request, explicit consent, fresh CJ/Shopify review, API-version pin, atomic comparison, stable idempotency key and durable live journal; 2,347 tests (183 focused combined).
- D18C: real operator-approved non-selling draft inventory change from zero to five. One acknowledged mutation transport invocation, independent target observation, no recovery redispatch. Commercial authority remains unverified.

## V2.8D/16–17 — pinned location and durable preparation (2026-12-06 UTC)

- D16: store/resource pinning, two consistent Shopify reads and review fingerprint; 2,205 tests.
- D17: local preparation consent, unique UUID, immutable evidence and transactional persistence; 2,255 tests (91 focused combined).
- Commit `fbabcd7` preserved these six new files.

## V2.8D/12–15 — positive-stock mapping and planning (2026-12-06 UTC)

- Positive CJ-managed US stock discovered for a hoodie variant: 25 managed units, nine listed shipping methods; distinct from the factory-only cap.
- Second inactive operator-attested mapping, both supplier-link reports verified; 2,121 tests at D13.
- D14: bounded hypothetical plan, two-unit buffer and five-unit lab cap; factory-only candidate rejected; 2,164 tests (95 focused combined). Commit `7a116ec`.
- D15: exact Shopify location and all six inventory levels verified read-only.

## V2.8D/1–11A — supplier integration and discovery (November–December 2026)

- Read-only JSON feed bridge and stale-feed gate; authenticated HTTPS connector with host/security controls.
- CJ authentication via API key/token exchange, catalog/variant/warehouse reads, warehouse eligibility and shipping-method review.
- Exact SKU review, draft-only inspection, local operator attestation and linked supplier reports. Mapping attestation is not commercial activation.
- Bounded discovery plus invalid SKU skip behavior for discovery only; strict mapping checks retained.
- Commit `3cff7e8`, 2,121 passing tests after discovery fix.

## V2.8B–C — controlled synthetic execution and recovery (November 2026)

- Read-only preflight and drift guard, atomic preparation, fake sender, recovery inspection, risk budget, store identity acknowledgments and locked real sender.
- Controlled two-item synthetic Shopify mutation, independently verified; V1 run 76 and durable batch reconciliation MATCH; 1,708 tests at V2.8C.
- Earlier controlled one-item experiment and V1 reconciliation also recorded during development.

## Earlier V2 foundation

- Supplier adapters, normalized feeds, mappings, dry-run comparisons and decisions, inventory planning, lifecycle and safety architecture.
- Durable notification outbox, retry/recovery and crash-restart safety (V2.7J checkpoint: 1,129 full tests).

## V1 — core store monitoring (September–October 2026)

- Shopify authentication and Admin GraphQL reads with cursor pagination; product/variant/inventory persistence; order detection and history; price and inventory change tracking.
- Cost and profit snapshots, alert lifecycle, logging, synchronization audit and daily store-health reporting.
- Reporting milestone commit `190fe1f`; later V1 refinements carried into V2 baseline.

## Next

V3 fulfillment automation design, beginning with read-only order/fulfillment eligibility and isolated synthetic fixtures. No V3 behavior shipped in this V2 baseline.
