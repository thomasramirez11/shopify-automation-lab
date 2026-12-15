# V2 final acceptance — development-store release

**Decision:** ACCEPTED for the explicitly bounded laboratory scope; NOT approved for commercial production or unattended synchronization.

**Evidence:** operator-supplied PowerShell final acceptance log from December 15, 2026 (file suffix `20261215-233948`), earlier original acceptance from December 10 local / December 11 UTC, and December 6 execution/reconciliation outputs. This report summarizes supplied evidence, not an independently performed API call or comprehensive source/security audit.

**Final accepted source:** `3a49687` on `v2-supplier-sync`. The technical release gates passed; documentation commit and tag still require operator verification.

## V2.9E final acceptance — December 15, 2026

| Gate | Observed result | Decision |
|---|---|---|
| Source compatibility | 8/8 delivered security files MATCH | PASS |
| Security commit | `3a49687` pushed to origin | PASS |
| Dependency compatibility | No broken requirements | PASS |
| Git path hygiene | 0 tracked sensitive-path matches; 0 ignore mismatches | PASS (limited scope) |
| Full regression | 2,630 passed, 1 skipped, 46.50 s | PASS |
| Architecture | 0 warnings, 0 dependency cycles, 0 parse errors; code-health scan completed without errors | PASS (heuristic review) |
| Historical reconciliation | MATCH / EXISTING MATCH, 0 inserts; offline | PASS |
| Fresh Shopify readback | MATCH / NOT WRITTEN, 0 inserts, 2026-12-15 23:37:26.252155 UTC | PASS |
| Working tree | Clean, synchronized with origin | PASS |

Additional safety evidence: both live-write process variables removed and `.env` search returned False. The two reconciliation invocations reported 0 CJ calls, 0 Shopify mutations and 0 existing SQLite database writes. Fresh location quantity was five, matching historical V1 run 81 / change 21. This is not a new supplier observation, new six-item inventory discovery or mutation attribution proof. No credential rotation evidence appears in this log.

## Original functional acceptance — December 10 local / December 11 UTC

The following historical results are retained as evidence of the original functional release, not re-observed in the final V2.9E session.

| Gate | Observed result | Decision |
|---|---|---|
| Safety switches | Process switches removed; `.env` switch search `False` | PASS |
| Test registry | 2 inactive mappings | PASS |
| Preparation | `LOCAL_PREPARATION_RECORDED_NOT_SENT`, original evidence retained | PASS |
| Simulation | `SIM_TARGET_OBSERVED`, 1 claim, 1 fake effect | PASS |
| Live journal | `ACKNOWLEDGED_NEEDS_READBACK`, original receipt retained | PASS |
| Durable reconciliation | `MATCH`, `EXISTING MATCH`, no insert during inspection | PASS |
| Fresh reconciliation | `MATCH` at 2026-12-11 01:21:07 UTC, no record inserted | PASS |
| Inventory isolation | 6 levels, 1 active location, 0 missing items, expected quantities | PASS |
| Repository hygiene | 7 requested paths ignored, only `.env.example` matched tracked-name check | PASS (limited check) |
| Regression | 2,383 passed in 58.33 s | PASS |
| Source commit | `a800177`, origin synchronized, working tree clean | PASS |

## Historical inventory isolation evidence (December 10 local / December 11 UTC)

| SKU or label | Expected | Observed |
|---|---:|---:|
| Auto shirt s | 8 | 8 |
| AUTO-shirt-L | 42 | 42 |
| AUTO-Cap-001 | 26 | 26 |
| Shoes test (no SKU) | 4 | 4 |
| CJBQ121119301AZ (cap draft) | 0 | 0 |
| CJGD117239401AZ (hoodie draft) | 5 | 5 |

The hoodie was the only target of the December 6 CJ-derived mutation. It was observed as a draft in the prior V1 run and checked by reconciliation. Keep both test products non-selling. No inventory or order writes were performed by the final verification commands. Shopify inventory permissions exist, but are not operator consent.

## Chain of evidence

- Supplier observation: 25 CJ-managed US units; buffered preview 23; capped laboratory quantity 5. These are historical supplier observations, not reserved stock.
- Preparation and simulation completed separately from explicit live execution consent.
- Live execution: 0 → 5, one acknowledged application transport invocation, independent `TARGET_OBSERVED`, no automatic redispatch.
- V1 run 81, inventory change ID 21: 0 → 5.
- Durable reconciliation recorded 2026-12-06 23:32:33.954124 UTC. Offline inspection recovered the same record; final fresh read created a new observation timestamp/fingerprint but did not replace the durable record. Different observation hashes are expected when timestamps differ.
- `MUTATION ATTRIBUTION PROVEN: False` and `COMMERCIAL AUTHORITY VERIFIED: False` are intended limitations, not failures of the laboratory test.

## Safe verification commands

Run from the accepted project root with `.venv` active. Do not execute historical live consent commands. Do not run `main.py` merely to reproduce run 81; later runs change the latest-run context.

```powershell
Remove-Item Env:CJ_LAB_LIVE_WRITES -ErrorAction SilentlyContinue
Remove-Item Env:SUPPLIER_SYNC_LIVE_WRITES -ErrorAction SilentlyContinue
Select-String -Path .env -Pattern '^\s*(CJ_LAB_LIVE_WRITES|SUPPLIER_SYNC_LIVE_WRITES)\s*=' -Quiet
python scripts/cj_shopify_mapping_attest.py --inspect
python scripts/cj_lab_prepare_local.py --inspect
python scripts/cj_lab_simulated_execution.py --inspect
python scripts/cj_lab_live_execution.py --inspect
python scripts/cj_lab_reconcile_readonly.py --inspect
python -m pytest -q
```

Optional fresh `python scripts/cj_lab_reconcile_readonly.py --read --sync-run 81` is appropriate only while run 81 remains the applicable latest successful snapshot; if it blocks, preserve the historical record and investigate. `python scripts/supplier_shopify_inventory_discovery.py` performs live reads; redact location addresses in shared output. New supplier or Shopify data may legitimately differ in later sessions.

## Release administration (pending)

1. Review the documentation against the actual repository and commit it separately. Keep private handoff, logs, credentials, and operational databases outside Git.
2. Use an annotated laboratory tag such as `v2.0.0-lab` only after verifying it is unused locally and remotely. Tag the reviewed documentation commit whose parent is the final accepted source `3a49687`. Push the tag to the intended private origin. Do not merge to `main` without a reviewed integration decision.
3. If a tag already exists, stop; do not force-move it. A tag is a stable release reference, not production deployment.
4. Recheck clean status and retain the final full commit ID/tag for V3.

## Exclusions and unresolved risks

This is not a penetration test, source-wide secret/history scan, dependency vulnerability scan, production release certification or proof of exactly-once distributed delivery. `pip check` only verifies installed dependency compatibility. Rotate real credentials if exposed in older archives; rotation was not confirmed in this acceptance. Supplier ownership, source freshness, allocation and guaranteed fulfillment are unverified. General autonomous scheduling, arbitrary commercial mapping activation, multi-store isolation and supplier-order execution are outside this acceptance. Local journals must be protected and preserved; inventory-history linkage and draft-alert filtering remain backlog items. A production release requires a distinct design, risk assessment and acceptance program.
