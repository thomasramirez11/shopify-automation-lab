# Shopify Automation Lab — Engineering Glossary

**Study edition 1.2 | V1, V2 and V2.9 | December 2026**

A living study guide for Thomas. These definitions connect engineering concepts to our project; they are not an exhaustive inventory of every lesson. Examples are simplified unless a specific verified checkpoint is named. No credentials, customer data or store-specific identifiers are included.

## How to study

Read five terms per session. Cover the definition, explain it in your own words, then explain where it appears in our application. Use the memory hooks to recall the concepts, not as substitutes for their definitions.

## 1. Python foundations

| Term | Meaning | Project connection / memory hook |
|---|---|---|
| Variable | A name bound to a Python object. | `quantity = 5` — a label attached to a value. |
| Dictionary | A mapping of keys to values. | Shopify JSON becomes dictionaries; look up `sku` by name. |
| List | An ordered, mutable collection. | Product variants, orders and alerts. |
| Tuple | An ordered collection whose element references cannot be reassigned. | A health status and its message returned together. |
| `None` | Python's singleton representing absence of a value. | Unknown inventory is not zero inventory. |
| Truthiness | Python's rules for interpreting objects in boolean contexts. | An empty list of critical reasons is false. |
| Function | A callable unit of behavior. | Calculate inventory summaries independently. |
| Parameter / argument | A parameter is a name in a function definition; an argument is the value supplied to a call. | Pass variants and thresholds into a reporting function. |
| Return value | The result supplied by a function to its caller. | A report builder returns a dictionary instead of printing it. |
| Early return | Ending a function before its remaining statements run. | Critical health conditions take precedence over attention conditions. |
| Exception | An object signaling an exceptional condition that interrupts ordinary execution. | A failed API request or invalid response. |
| `try/finally` | A construct that runs cleanup when the protected block exits normally or unwinds. | Remove a temporary live-write switch after an operation; not a guarantee after abrupt process death. |
| Class / instance | A class defines behavior and structure; an instance is an object of that class. | `ReportService` is a class; the configured service is an instance. |
| Dataclass | A class decorated with `@dataclass` to generate common methods from fields. | `_SnapshotInputs` groups repository results. |
| Decorator | A callable that transforms a function or class at definition time. | `@dataclass(frozen=True)`. |
| Type annotation | A declaration of intended type, generally not enforced automatically at runtime. | `products: list[dict]` communicates expected input. |
| Callable / lambda | A callable can be invoked; a lambda creates a small anonymous function. | Inject the existing line-item lookup into profitability calculations. |
| Pure function | A function whose result depends only on its inputs and which has no observable side effects. | Health classification based on supplied reasons. |
| Shallow immutability | Protection of outer references without freezing all nested objects. | A frozen dataclass can still contain mutable lists. |

## 2. Architecture and maintainability

| Term | Meaning | Project connection / memory hook |
|---|---|---|
| Module | An importable unit of Python code. | `services/report_health.py`. |
| Package | A collection of related importable modules under a shared namespace. | `supplier/lifecycle/`. |
| Public interface | The supported way other code calls a component. | Existing `ReportService` methods stay usable after extraction. |
| Separation of Concerns (SoC) | Separate distinct responsibilities rather than mixing them. | Calculations are separate from terminal rendering. |
| Single Responsibility Principle (SRP) | A component should have a focused responsibility or reason to change. | Profitability calculations should not handle authentication. |
| Cohesion | How closely related a component's responsibilities are. | Group order display functions together. |
| Coupling | How strongly one component depends on another. | Keep reporting independent of supplier execution. |
| Dependency injection | Supply a component's dependencies rather than having it construct them internally. | Give a report function a repository lookup callable. |
| Protocol | A structural type contract describing expected operations. | Application presentation ports define what the terminal adapter must provide. |
| Adapter | A component translating one interface into another. | TerminalWorkflowPresenter connects application ports to CLI output. |
| Facade | A stable, simplified access point to underlying components. | The original presenter import path remains available after extraction. |
| Orchestration | Coordinating the order and interaction of multiple operations. | Collect inputs, calculate summaries and assemble the report. |
| Refactoring | Improve internal structure without intentionally changing observable behavior. | V2.9 extracts reporting and display responsibilities. |
| Technical debt | Future maintenance effort caused by accumulated design compromises. | Long, mixed-responsibility modules need review before V3. |
| Code smell | A signal of a possible design problem, not necessarily a bug. | A 250-line function deserves investigation. |
| AST (Abstract Syntax Tree) | A structured representation of parsed source syntax. | The audit counts functions, classes and imports without executing the application. |
| Circular dependency | A chain of dependencies that returns to its starting module. | The architecture scanner found no cycles under its rules. |
| Cyclomatic complexity | A control-flow metric related to independent paths. | Our scanner uses approximate decision counts, not formal cyclomatic complexity. |
| DRY (Don't Repeat Yourself) | Avoid duplicating knowledge that should have one source of truth. | Reuse a genuinely shared validation policy; do not blindly merge unrelated checks. |

## 3. APIs and commerce

| Term | Meaning | Project connection / memory hook |
|---|---|---|
| API | A defined interface through which software communicates with another system. | Python requests Shopify and CJ data. |
| REST | An architectural style centered on resources and standard web semantics. | CJ exposes HTTP API endpoints. |
| GraphQL | A query language and execution model for API data. | Request Shopify products, variants and inventory fields. |
| Query / mutation | In GraphQL, a query reads data; a mutation requests a state-changing operation. | Inventory discovery versus setting inventory. |
| JSON | A text format for structured data exchange. | API response bodies and canonical evidence serialization. |
| OAuth client credentials | A flow where an application authenticates using its own credentials to obtain an access token. | Shopify authentication for the development store. |
| Access token | A credential used to authorize requests within granted permissions. | Never print or commit Shopify or CJ tokens. |
| Scope | A permission defining which resources or actions an API credential may access. | `read_inventory` versus `write_inventory`. |
| Pagination | Retrieving a large result set in pages. | Shopify cursor-based product retrieval. |
| Rate limiting | Restricting request frequency or cost. | Supplier integration must respect provider limits and avoid uncontrolled retries. |
| SKU | A merchant-defined stock-keeping identifier; not inherently globally unique. | Match candidate supplier variants to Shopify variants with additional identity checks. |
| Variant | A specific version of a product, such as a size or color. | The dog hoodie Style 1 XS is one variant. |
| Inventory level | Quantity state for an inventory item at a particular location. | The lab change targeted one exact item and location. |
| Source of truth | The designated authoritative system for particular data. | CJ observation is not proof that the merchant owns or controls commercial stock. |
| Webhook | An event notification sent to a receiving endpoint. | Future fulfillment work can use verified event ingestion; not claimed here as released V3 functionality. |

## 4. Databases, reliability and distributed systems

| Term | Meaning | Project connection / memory hook |
|---|---|---|
| SQLite | An embedded relational database engine stored locally. | Product, order, inventory history and operation journals. |
| Schema | The structure and constraints of a database. | Tables, columns, unique keys and integrity rules. |
| Primary key / foreign key | A primary key identifies a row; a foreign key references a key in another table. | Inventory history should eventually reference its sync run directly. |
| Transaction | A group of database operations committed or rolled back together. | Durable local dispatch claims before remote calls. |
| Atomicity | A transaction is treated as a single all-or-nothing unit within its defined boundary. | A local transaction does not automatically include a remote Shopify mutation. |
| Durability | Committed changes persist across ordinary restarts under the storage system's guarantees. | Inspect the saved execution journal after a restart. |
| Idempotency | Repeating the same logical operation has no additional intended effect. | Reuse the same operation identity; do not create a new one to retry blindly. |
| Replay protection | Prevent unauthorized or duplicate reuse of a previously accepted action. | A durable dispatch claim blocks another application dispatch. |
| Compare-and-set (CAS) | Update only if the current value matches the expected value, atomically at the provider. | Shopify lab baseline 0, target 5. |
| Concurrency | Multiple operations can overlap in time. | Another process may alter stock while our plan is being prepared. |
| Race condition | Results depend on the timing or interleaving of operations. | Two operators could otherwise attempt the same dispatch. |
| TOCTOU | Time-of-check to time-of-use gap in which verified conditions may change. | Fresh reads plus atomic quantity comparison reduce the risk of stale writes. |
| Write-ahead intent | Persist the intention to act before invoking a remote side effect. | Local claim saved before a Shopify mutation attempt. |
| Ambiguous commit | A remote operation may have succeeded even if its response was lost. | Timeout does not imply the inventory mutation failed. |
| Readback | Independently observe state after an attempted operation. | Verify five units at the intended Shopify location. |
| Reconciliation | Compare evidence from multiple systems against the intended state. | Execution acknowledgment + Shopify readback + V1 history change 21. |
| State machine | A model of allowed states and transitions. | Preparation, claim, acknowledgment and recovery states. |
| Transactional outbox | Persist an outgoing message intent with related local state so a worker can deliver it later. | V2 notification outbox supports durable recovery; not an unconditional exactly-once guarantee. |
| Dead-letter queue | A holding area for messages or operations that cannot proceed normally. | Failed supplier work can be escalated for human review. |
| Retry / backoff | A controlled repeat attempt and a delay policy between attempts. | Suitable for some reads; our pinned live mutation has no automatic retry. |
| Audit trail | Recorded evidence of events, decisions and outcomes. | Separate preparation, execution and reconciliation records. |
| Database trigger | SQL logic executed automatically on a defined database event. | Reconciliation records reject ordinary UPDATE or DELETE attempts; not tamper-proof against an administrator. |

## 5. Cybersecurity

| Term | Meaning | Project connection / memory hook |
|---|---|---|
| Authentication | Verify the identity of a caller. | Obtain a valid API token. |
| Authorization | Decide whether an identified caller may perform a specific action. | A token with a write scope is not sufficient operator consent. |
| Least privilege | Grant only the access needed for a task. | Read-only commands do not need to perform mutations. |
| Defense in depth | Use multiple independent or complementary safeguards. | Pinned identity, consent, safety switch, claim, CAS and readback. |
| Fail closed | Refuse an operation if necessary safety conditions cannot be established. | Missing evidence means no dispatch. |
| Input validation | Check supplied data against required constraints before using it. | Reject invalid quantity, identifier or fingerprint. |
| Secret management | Protect credentials through storage, access control, rotation and safe handling. | `.env` stays local; `.env.example` contains placeholders only. |
| SHA-256 | A cryptographic hash producing a 256-bit digest. | Detect mismatch in evidence or normalized source text; a hash alone does not authenticate the author. |
| Fingerprint | A digest or other identifier used to compare specific content. | Match the expected replacement source before extraction. |
| Integrity | Protect data against unauthorized or accidental alteration. | Reconciliation hashes and local record constraints. |
| Explicit consent | A deliberate, specific authorization for a defined action. | Preparation consent, simulation consent and real mutation consent are different. |
| Risk budget | A limit on permitted exposure or impact. | The five-unit lab cap bounds the experiment; it does not prove stock ownership. |
| Security boundary | A separation across which data or permissions must be checked. | Local evidence is not the same as remote provider authority. |

## 6. Testing, Git and release engineering

| Term | Meaning | Project connection / memory hook |
|---|---|---|
| Unit test | Test a small component in isolation. | Health classification with known input reasons. |
| Integration test | Test interactions between components. | Reporting workflows and SQLite repositories. |
| Regression test | Test that a previously supported behavior still works. | Full suite after each V2.9 refactor. |
| Characterization test | Capture existing observable behavior before restructuring code. | Same exact CLI output before and after the C/1 extraction. |
| Fixture | Reusable test setup or representative data. | Synthetic Shopify order and product dictionaries. |
| Mock / fake | A mock observes or specifies interactions; a fake is a simplified working substitute. | The offline inventory provider is a fake, not real Shopify. |
| Dry run | Evaluate or preview a proposed operation without applying its intended external mutation. | Read-only supplier planning; may still perform reads or explicitly documented local writes. |
| Static analysis | Analyze source without running its application logic. | Code health and import audit tools. |
| Acceptance criteria | Defined conditions that must be satisfied for a checkpoint. | Focused tests, full regression and clean architecture scan. |
| Atomic commit | A self-contained Git change containing all related implementation and test files. | Commit companion modules with their caller; the earlier B/3 follow-up repaired a missing-file checkpoint. |
| Working tree | The checked-out files on disk. | `git status --short` shows modified and untracked files. |
| Staging area | The selected content that will form the next commit. | `git diff --cached --name-only` verifies exactly what is staged. |
| Branch | A movable reference to a line of development. | `v2-supplier-sync`. |
| Git tag | A named reference to a particular Git object, normally a release commit or annotated tag. | Our planned `v2.0.0-lab` baseline. |
| Release candidate | A proposed release version undergoing final acceptance. | V2.9E technical acceptance passed; the documentation commit and tag remain administrative gates. |
| Behavioral equivalence | Two implementations behave the same for specified observations and inputs. | Characterization tests support equivalence for covered cases, not a mathematical proof for all inputs. |

## 7. Security hardening and release engineering — V2.9D–E

| Term | Meaning | Project connection / limitation |
|---|---|---|
| Golden master testing | Capture existing observable output as a reference for later comparisons. | Report formatter: compare text, including whitespace. Reference output may itself contain defects. |
| Side effect | An observable effect beyond returning a value. | Printing, changing a list, writing a journal or calling an API. |
| Deep copy | A recursively copied object graph, subject to each object’s copy semantics. | Copy nested input dictionaries before presentation tests. |
| Argument unpacking | Expand a collection into positional or keyword arguments. | `fn(*args, **kwargs)` passes recorded test inputs. |
| Standard output (stdout) | The normal program output stream. | `capsys.readouterr().out` captures printed reports. |
| Standard error (stderr) | The separate diagnostic output stream. | Tests can verify that a successful formatter emits no unexpected diagnostics. |
| Trust boundary | A boundary across which data or actions move between different trust levels. | Validate supplier data, configured destinations and provider responses. |
| Transport security | Protection of information in transit. | HTTPS and certificate checks; this alone does not authorize inventory changes. |
| Host allowlisting | Restricting communication to permitted hostnames. | Shopify client accepts canonical myshopify.com hostnames; caller must still pin the intended store. |
| TLS certificate verification | Validating the server certificate and hostname against trusted roots. | `verify=True`; not certificate pinning or proof of business authorization. |
| HTTP redirect | A response instructing the client to access another URL. | Reject redirects before another request can forward credentials. |
| Error sanitization | Removing sensitive or untrusted material from diagnostic output. | Report generic GraphQL errors without raw provider response text. |
| Security regression testing | Testing whether established defensive behavior still holds. | Verify redirects and invalid tokens remain rejected. |
| Threat modeling | Identify assets, trust boundaries, threats and mitigations. | Consider credential exposure, duplicate dispatch and wrong-store operations. |
| Attack surface | Interfaces or entrypoints that may be exposed to misuse. | CLI entrypoints, API clients, configuration and local databases. |
| Security invariant | A required security property that must hold in the applicable system states. | No dispatch through the controlled workflow before a durable claim. |
| Egress policy | Rules that constrain outbound network destinations and traffic. | Host validation is one control; DNS/IP-level restrictions are separate. |
| Git index | The staged snapshot used to construct a commit. | Review the exact indexed paths before committing a security package. |
| Security regression | A change that weakens a previously established defensive property. | Re-enabling automatic redirects could weaken transport protection. |
| Smoke test | A small check of essential functionality in a real environment. | Authenticate and perform the pinned read-only reconciliation after transport hardening. |
| Release gate | A required condition for accepting a release candidate. | Tests, path hygiene, architecture scan and fresh readback must pass before tagging. |
| Evidence provenance | Information about where evidence came from and how it was obtained. | Historical durable readback versus a fresh provider observation. |
| Dependency vulnerability scan | Compare installed or declared dependencies against known vulnerability advisories. | Different from pip check, which checks dependency compatibility. |
| Secret history scan | Search Git history for potential credential contents. | Different from checking ignored filenames; rotate exposed credentials even if removed from Git. |

## 8. Final release and continuity

| Term | Meaning | Project connection / limitation |
|---|---|---|
| Release baseline | A reviewed version-controlled starting state for later development. | V3 starts from the verified annotated V2 laboratory tag, not an arbitrary working tree. |
| Annotated tag | A Git tag object with metadata and a message pointing to another object. | `v2.0.0-lab` identifies the final reviewed commit; a tag is not deployment. |
| Peeling a tag | Resolving a tag to the underlying object it refers to. | `git rev-parse v2.0.0-lab^{commit}` identifies the release commit. |
| Definition of done | Agreed conditions that must be satisfied before calling a scope complete. | Nine V2.9E technical gates passed; release administration remains separate. |
| Technical handoff | Documented transfer of context, evidence, limitations and next steps. | Our V2 continuity files and private V3 prompt preserve the architecture and safety decisions. |

## Review anchors

- V1: explain how Shopify products become persistent inventory history.
- V2: explain why 25 supplier-observed units became a five-unit laboratory target and why that is not commercial stock authority.
- V2 recovery: explain why a lost response does not justify another mutation attempt.
- V2.9: explain why we compare exact output rather than just checking that a refactored function executes.
- Git: explain why an accepted commit should contain every new module imported by changed code.

## Maintenance rule

Add each new term with a concise definition, a project example and its main limitation. Keep roadmap examples clearly labeled. This glossary is an educational companion, not an API specification, security certification or production-readiness statement.
