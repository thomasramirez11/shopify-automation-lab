# Engineering glossary — V3A addendum (candidate)

Keep `docs/v2-lab-release/ENGINEERING_GLOSSARY.md` unchanged as the historical study baseline. Add these terms to the living study guide at acceptance.

| Term | Definition | V3A example / limitation |
|---|---|---|
| Domain model | Structured representation of business concepts. | Order, fulfillment order and fulfillment-order line item are distinct immutable observations; not proof of remote state. |
| Fulfillment order | Shopify resource representing work assigned for order fulfillment. | One customer order may produce several groups; not itself a shipment. |
| Outstanding quantity | Units still requiring fulfillment within a group. | `remainingQuantity`, not original `totalQuantity`; observation can become stale. |
| Capability restriction | Expose only the operations needed by a component. | Fixed query methods; not a Python or operating-system sandbox. |
| Data minimization | Collect only what is needed for a purpose. | No customer address, name, email or phone fields; order IDs can still be sensitive. |
| Structural typing | Type compatibility based on supported attributes or methods. | `QueryTransport` Protocol accepts a real adapter or fake; annotations alone do not enforce trust. |
| Frozen dataclass | Dataclass that prevents normal field reassignment. | Normalized groups and tuple fields; not a cryptographic integrity mechanism. |
| Deterministic policy | Same inputs and rules yield the same decision. | `evaluate_order`; separate from timestamps and network calls. |
| Scope-limited visibility | Accessible records are constrained by granted permissions. | `VISIBLE_SCOPE_ONLY`; no visible fulfillment orders is not evidence of no work. |
| Bounded discovery | Limit resource usage and reject over-limit results. | 10 groups / 20 lines per group; no full pagination claim. |
| Review candidate | A policy classification that merits operator review. | `LOCAL_REVIEW_CANDIDATE` is explicitly not permission to ship. |
| Deny by default | Refuse an unrecognized or unconfigured action or route. | Empty routing rules cannot classify a local candidate. |

Review question: why can a fully paid test order still be blocked, and why is a local review candidate never consent to create a fulfillment?
