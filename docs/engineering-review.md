# Backend/database portfolio review

Reviewed December 4, 2026 for a Summer 2027 software engineering internship project portfolio. The complete source/history/test review preceded repository edits. Findings below distinguish the original state from the improvements and observed verification. This is a technical assessment, not a claim about hiring outcomes.

## Initial host impression and positioning

The original README immediately identified a university assignment, discussed a reviewed course handout and pending report/presentation deliverables, then listed many UI features. Transaction design and real database evidence appeared much lower, among local schema names and historical verification notes. In a 30–60 second scan it risked looking like a class CRUD application despite stronger implementation evidence.

The strongest supported story is **a team-built retail ordering backend emphasizing atomic checkout, inventory consistency, authorization, and relational integrity under concurrent requests**. A reviewer has reasons to continue: inspect the checkout SQL, follow the token and stock locks, and run real MySQL failure/race tests. It supports backend/database positioning more directly than infrastructure-at-scale positioning. No throughput, production use, or distributed-systems claim is warranted.

The revised landing page leads with this story, architecture, actual transaction flow, named evidence sources, attribution, and current limits. Academic materials remain linked and preserved. The project tree includes all current workflow modules and verification configuration.

## Checkout and concurrency assessment

See [transactions.md](transactions.md) for the complete HTTP → validation → authorization → transaction → locks → writes → commit/rollback → response trace.

| Scenario | Implementation judgment and evidence boundary |
| --- | --- |
| Two buyers want the remaining stock | InnoDB locking current reads serialize stock decisions; guarded decrements and non-negative checks provide additional protection. The real competing-buyer test commits one order and leaves zero stock. |
| Duplicate/retried checkout | Unique token insertion and locking read serialize the same checkout across connections. A committed result is reused. Real tests assert one order, payment, token, and deduction. Different tokens are not deduplicated. |
| Stock/price changed after review | Advisory UI stock is rechecked under locks; reviewed prices are compared with locked current prices. Real tests reject changed stock/prices without partial orders and require fresh price review. |
| Failure after some writes | The order, lines, stock, demo payment, and token share one transaction. A forced real unique payment-reference failure occurs after order/item/inventory writes; assertions check rollback and successful retry. This is stronger evidence than asserting `rollback()` on a mock. |
| Concurrent cancellation | Customer and manager paths lock the same parent order and require `PLACED`. Restoration and terminal status commit together. Real duplicate and cross-role races restore once. A missing later stock row rolls back earlier restoration. |
| Supplier stock updates | Complete receipt locks its supplier order and atomically adds stock per line. Real tests cover duplicate receipts, receive/cancel races, independent orders updating the same stock, missing inventory creation, and late-line overflow rollback. |
| Return/payment/delivery conflicts | Parent customer-order locks serialize dependent state changes. Real tests cover repeated return approval, approval/rejection, payment attempt/status races, and delivery scheduling/cancellation. |
| Stale administrative edits | Inventory compares expected quantity/reorder values under lock. Other forms use latest-record or expected-state checks. These are application protocols, not blanket optimistic-version guarantees. |
| Untested concurrency/failures | No dedicated checkout-versus-live-manager-edit or checkout-versus-supplier-receipt race; no crash, network-partition, multiprocess, sustained-contention, or commit-ambiguity fault injection. Request-start barriers do not enumerate all interleavings. |

Checkout is atomic for its implemented InnoDB database writes. Successful confirmation is not a real payment or shipment. Lock ordering reduces deadlock risk but does not eliminate it: joined checkout reads may lock product rows across stores, and foreign-key/other workflows acquire additional locks. Isolation is inherited from the server; the verified configuration is documented. Automatic deadlock retry is absent.

## Backend architecture and response behavior

- Flask serves HTML and static assets; `/parts` supplies a small JSON read endpoint. There is no comprehensive REST API, API versioning, or separate frontend application.
- Blueprints group accounts, administration, purchasing, payments, returns, deliveries, reports, and personnel/store management. `orders.py` shares restoration/state transitions; `db.py` centralizes connections and transaction context management.
- SQL and request handling remain colocated. Checkout/cancellation explicitly manage connections, while most other workflows use the transaction context manager. This is manageable at the current scope; consolidating every module into new layers would be a presentation-driven rewrite.
- Validation happens before and inside transactions where it protects relational assumptions. SQL values are parameterized; sort fragments/table choices are allowlisted/static. `Decimal` calculations match database money columns.
- Mutations use form POSTs and redirects with feedback. The JSON parts endpoint returns 500 on database failure; the general database handler returns a generic 503 page. This pre-existing inconsistency was documented, not changed for presentation.
- Dynamic responses use `Cache-Control: no-store`; forms receive CSRF tokens. Expected exceptions become safe user feedback. Original raw connector-exception logging could disclose identifiers/rejected values; the focused fix retains operation/type/error code and omits exception text/tracebacks.
- No connection pool, shared rate-limit store, metrics/trace infrastructure, or query performance work is present. These are limits rather than evidence of production infrastructure engineering.

## Database design

The schema is explicit, relational, and backed by InnoDB. Entity tables separate customers, stores, suppliers, employees, and products. Orders belong to a customer and store; a supplier owns each current product. This models one supplier per current product, not a general multi-supplier catalog.

Composite primary keys on `(store_id, part_id)`, `(order_id, part_id)`, and `(supplier_order_id, part_id)` prevent duplicate stock/line identities. Returns use a composite foreign key to an actual purchased item. Unique usernames/emails, part numbers, delivery order/tracking identifiers, payment references, and checkout tokens enforce their intended identities. Positive quantity/non-negative stock and monetary checks complement application validation. Foreign keys prevent orphaned relationships and preserve referenced history.

`unit_price_at_order`, supplier `unit_cost`, and order shipping addresses intentionally snapshot purchase facts. Existing receipts use saved quantities/prices even after catalog price changes. Descriptive product names/numbers still join current products; no claim of a completely immutable receipt is made.

Foreign-key and key indexes support these joins/lookups. No `EXPLAIN`, workload benchmark, or measured index optimization supports calling the design optimal. Date/status reporting may need measured composite indexes at greater scale. Cross-row rules such as total eligible returns, valid state transitions, supplier membership, and one successful payment depend on cooperating application transactions. Direct SQL writers can violate those rules despite valid foreign keys. Stock movement history, partial supplier receipts, and historical stock/personnel snapshots are not modeled.

The tracked schema snapshot initializes fresh installations; `001_checkout_requests.sql` is the additive migration. Initialization refuses non-empty schemas and uses synthetic seeds with disabled passwords. MySQL DDL is not transactionally reversible, and the migration has no version ledger or incompatible-table repair mechanism.

## Targeted security review

The tracked tree and reachable history were checked for sensitive filenames, private-key blocks, common provider-token patterns, credential-bearing URLs, configuration assignments, and data exports. No potentially exposed credential was identified in that targeted scan. No external credential testing or rotation was performed. A targeted scan is not a guarantee that no secret could exist in any form.

Configuration comes from environment variables/ignored `.env`; the example contains placeholders. The app requires a Flask signing secret, but does not reject a user who leaves the example placeholder unchanged, so setup explicitly requires replacing it. Seed accounts have no usable password. Hidden CLI prompts hash chosen passwords; signup ignores supplied employee roles and creates customers only. No default manager password or public privilege-assignment endpoint was found.

SQL binding/allowlists, Jinja escaping, customer ownership predicates, CSRF checks, supported password hashes, generic user-facing database errors, and manager role reads provide meaningful controls. CORS is not broadly enabled. Cookies use HttpOnly and SameSite=Lax; Secure must be enabled for HTTPS. Signed cookie sessions are not encrypted storage; use synthetic addresses for demonstrations.

Deployment limitations remain: anonymous demo users share customer 1, login throttling is per-process/IP, managers intentionally have global store permissions, and most operations do not synchronize role revocation with requests already authorized. Production WSGI/TLS, shared throttling, and deployment configuration are absent. Making source public does not imply exposing a live demo or database.

## Test quality, reproducibility, and CI

[testing.md](testing.md) classifies every suite and maps meaningful invariants to test names. The ten non-MySQL suites combine pure unit checks and Flask integration with mocked connections. The separate MySQL suite exercises actual SQL/constraints/transactions and includes rendered-form application flows plus concurrent requests. There is no checked-in browser automation; prior course browser evidence is historical.

Before this review, direct runtime versions were pinned, but MySQL provisioning was manual and there was no CI/container setup or lint configuration. The isolated runner already avoided development-schema mutations and retained generated test schemas. It depended on an externally supplied Flask secret before importing the app; it now generates one for the test process when absent.

Added CI installs runtime/development dependencies, checks Python correctness and JavaScript syntax, runs the mocked suites, starts the same disposable MySQL 8.4 service documented for local use, and runs all real-database tests. Credentials/signing keys are generated per run and masked; no production credentials or repository secrets are required. Container teardown runs even after a failure. The service uses localhost port 3307 and tmpfs instead of a development volume.

Direct dependencies, major CI action versions, Python/Node versions, and the MySQL LTS series are specified. Transitive Python packages and the database image digest remain unlocked; the environment is reproducible by documented procedure, not bit-for-bit identical. There is no frontend package/lockfile or production build command. No tracked generated output is required by CI.

## Attribution and publication clearance

December 8 update: the repository owner explicitly confirmed his substantial technical implementation work. The [current contribution statement](phase-iii-report.md#technical-contribution-statement) records the schema/setup, Flask backend/API, transactional checkout, inventory consistency, rollback, idempotency, tests, CI/reproducibility, and documentation work. The overall project remains a team/course project, with other members retaining credit for their contributions.

The owner also confirmed teammate agreement to public release and course permission for public source publication without additional restrictions. This resolves the publication prerequisites raised in the December 4 review. A complete teammate contribution roster is not supplied, and no teammate names or responsibilities have been invented or removed. Git author metadata alone is not treated as proof of sole authorship.

The owner has authorized publication after the final validation and hosted CI checks:

1. Preserve team attribution and the owner's specific technical contribution statement.
2. Add no project-wide open-source license or additional reuse permission, as directed by the owner. Preserve the vendored Bootstrap license and all third-party notices.
3. Commit and push the reviewed release changes, verify the resulting GitHub Actions run, and change visibility only after that commit passes CI. See the [release audit](public-release-audit.md) for local validation and the release gate.

Remaining production limitations listed above are not blockers to publishing source honestly as an academic engineering project. They are blockers to presenting it as production-ready or deploying it publicly without further work.

## Verification results

Local verification on December 4, 2026 used a clean Python 3.14.5 virtual environment and a disposable MySQL **8.4.13** container. No local `.env` or development database was used.

| Check | Observed result |
| --- | --- |
| Fast discovery | **209 discovered: 135 passed, 74 pre-existing opt-in MySQL skips**; zero failures/errors |
| Isolated MySQL runner | **74 passed**, zero failures/errors/skips, including **19 concurrent-request cases** |
| Distinct tests passed across both modes | **209** (the 74 skipped in fast discovery all ran separately) |
| Python correctness lint | `python -m ruff check .` passed |
| Dependency consistency | `python -m pip check` passed |
| Frontend verification | `node --check static/app.js` passed; no frontend lint/build pipeline exists |
| Schema initialization | Tracked schema, additive migration, and synthetic seed imported successfully; **14 InnoDB tables**, **9 CHECK**, **18 foreign-key**, **14 primary-key**, and **9 unique constraints** observed |
| Migration rerun | `flask --app app migrate` succeeded twice on the initialized isolated schema |
| Diff hygiene | `git diff --check` passed; local Markdown file targets and both YAML files validated |

Verified database isolation was `REPEATABLE-READ`, with strict transactional SQL mode and `ONLY_FULL_GROUP_BY`. The disposable test container was stopped/removed after inspection. Persistent development data and credentials were not accessed. Test logs were kept outside the repository.

Only application error logging changed: exception text/tracebacks became operation/type/error-code messages. Business behavior, routes/responses, schema, and transaction logic were preserved. The runner's test-only secret fallback fixes clean-clone execution. Two logging regressions were added; no existing test assertion/method/decorator was changed, deleted, weakened, or disabled. No new skip/xfail was introduced.

The repository has no JavaScript package lockfile because it has no Node package manifest. `requirements.txt` and all four SQL files remain tracked and unchanged. No real credential, local `.env`, database dump, generated output, screenshot, or private user data was added to the proposed files. No unsupported individual contribution claim was introduced. No commit, push, history rewrite, or visibility change was performed.
