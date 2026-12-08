# Public release audit

Reviewed December 8, 2026 for a Summer 2027 SWE portfolio. Source baseline: `0f15230b69f567005429e23610fa1854ba7fe464`, plus the local documentation, ignore-rule, and CSS-comment changes listed below.

**A. SAFE TO MAKE PUBLIC: YES.** No exposed credential or technical release blocker was identified. On December 8, 2026, the repository owner confirmed teammate agreement to public release and course permission for public source publication without additional restrictions. The owner authorized one release commit, a normal push to the existing remote, and public visibility only after that commit passes GitHub Actions. No history rewrite or force push is authorized.

## Publication clearance

**B. Blocking issues: none identified after the owner's confirmation.**

- **Team permission:** the owner confirmed that teammates agreed to public release. Team/course attribution remains intact. His substantial personal technical work is recorded in the README and [contribution statement](phase-iii-report.md#technical-contribution-statement); the project is not represented as solo.
- **Course permission:** the owner confirmed that the course permits public source publication without additional restrictions. This resolves the earlier review concern about the course-derived requirements summaries and submission documentation. No course files or attribution were removed.
- **Licensing decision:** at the owner's express direction, no project-wide open-source license or additional reuse permission is added. Existing third-party licenses and notices remain intact.

A complete teammate contribution roster has not been supplied; no names or responsibilities have been invented. The owner's publication clearance is recorded separately from Git author metadata and the contribution statement.

## Security and privacy findings

The review covered the current tracked tree, local untracked/ignored filename inventory, every file version across all locally available branches/tags/reflogs, commit identities/messages, and Git object integrity. There were **17 commits, 197 distinct historical blobs, and 93 historical file paths** at the source baseline. The clone is not shallow; `git fsck --full --no-reflogs` reported no errors or dangling objects. Remote-only deleted branches, hidden pull-request refs, and server-side unreachable objects are outside this local-history scope.

| Item | Finding |
| --- | --- |
| Passwords, MySQL credentials, API keys, provider tokens, private keys | No potentially exposed real value found in the targeted full-blob scan and manual review. Configuration reads environment variables. Credential-URL, provider-token, key-block, literal-secret, email, private-network URL, and user-path searches were reviewed. |
| Environment files | No real `.env` in the working tree or available history. Only `.env.example` is tracked; its values are placeholders. `.env` and `.env.*` are ignored, with the example explicitly allowed. |
| Test secrets | Tests contain clearly test-only signing secrets, CSRF tokens, and fixture passwords. Seeded accounts use `!disabled!`; integration passwords are generated. These do not supply a working application/database account. Documentation generates test credentials at runtime. |
| Personal information | Git author/committer metadata contains the owner's Gmail address on all 17 commits. That address will be visible with public history. No teammate names, emails, student IDs, real customer details, or personal phone numbers were found in tracked contents. |
| URLs and paths | No private service/course URLs, credentials in URLs, or personal absolute filesystem paths found. URLs are localhost, public Bootstrap references, and the standard SVG namespace; generic `/path/to/...` setup examples are not personal paths. |
| Database files | `schema.sql` is schema-only; `seed.sql` contains synthetic example contacts/products/addresses and disabled passwords. The additive migration contains DDL only. No data dump, SQLite file, archive, PDF, or office document exists in available tracked history. |
| Generated files | `.venv`, caches, and bytecode are local ignored files. No tracked build output, logs, or screenshots were found. Vendored Bootstrap CSS is an intentional runtime asset with its MIT notice/license preserved. |

Gitleaks **v8.30.1** independently scanned all 17 commits and the current release files (including the uncommitted audit edits): **no leaks found** in either scan. It ran in a container with networking disabled and read-only source mounts. The targeted full-blob scan additionally reviewed filenames, personal information, private URLs, and paths beyond secret-pattern detection.

The Gmail exposure is a privacy decision for the owner before release. No history rewrite is warranted by a discovered credential, and none was attempted. This review does not guarantee detection of every possible encoded or unknown secret format.

Application controls inspected include parameterized SQL/static allowlists, ownership predicates, database-backed roles, CSRF on writes, supported password hashes, generic database-error responses, cookie flags, and localhost binding. Known limits remain explicit: signed cookies are not encrypted, anonymous demo users share customer 1, login throttling is per process, and most operations do not synchronize role revocation with already-authorized requests. The app accepts a user-supplied placeholder signing key if setup instructions are ignored. These do not prevent honest source publication, but the repository is not a production deployment configuration.

## Course and team material review

No professor-provided implementation, answer key, grading rubric, Canvas export, lecture slides, or original assignment PDF was found in the current tree or available file history. The academic Markdown files contain project descriptions, requirements summaries, course submission instructions, and historical verification claims. Their references to local Phase I/II report copies do not mean those copies are in Git.

Historical browser checks in the academic report are not independently reproducible from the repository; they remain explicitly described as historical. Current release claims rely on the checked-in tests rerun for this audit. No earlier planned member responsibilities were converted into completed work. On December 8, the owner explicitly confirmed implementing the MySQL schema/setup, Flask backend/API, transactional checkout, inventory consistency, rollback/error handling, idempotency, concurrency tests, unit/real-MySQL tests, CI/reproducibility, and documentation/setup improvements. That statement now supports the personal contribution section; it is distinct from Git evidence and does not imply that the overall project was solo.

## Implementation and claim review

| Portfolio claim | Implementation and supporting evidence |
| --- | --- |
| Relational design and MySQL | Explicit MySQL DDL, 14 InnoDB tables, composite inventory/item keys, saved order prices, unique identities, foreign keys, and CHECK constraints; imported and inspected on real MySQL. |
| Backend and API | Flask/Jinja application with workflow blueprints, explicit SQL, and `GET /parts` JSON. This is not a full REST API or a separate frontend/service architecture. |
| Atomic checkout and rollback | `place_demo_order` in [app.py](../app.py) starts one transaction for token, order, lines, guarded stock decrements, and pending demo payment. `test_payment_constraint_failure_rolls_back_entire_checkout` causes a real unique constraint error after earlier writes and verifies rollback plus retry. |
| Inventory consistency | Sorted locking stock reads and guarded decrements; cancellation/returns use the original store and lock the parent order; complete supplier receipts atomically add stock and change status. Stale inventory forms compare displayed values under lock. |
| Idempotency | Unique checkout token serializes same-token requests and reuses the committed order. Different tokens remain different purchases; there is no general payload-hash API or external payment deduplication protocol. |
| Concurrency | 19 real-database request-race cases cover competing buyers, duplicate checkout/cancellation, return decisions, payment attempts/statuses, supplier creation/receipt/cancel, store creation, and delivery/cancel. Tests use separate connections and request-start barriers. |
| Automated tests and CI | 135 unit/mocked cases plus 74 real-MySQL cases. Rendered forms use Flask's test client; no checked-in browser JavaScript automation. The hosted workflow has a successful run for the baseline commit. |

The suite does not prove every interleaving, multi-process behavior, crash recovery, commit-ambiguity handling, partition tolerance, or distributed exactly-once semantics. It does not benchmark throughput or latency. Server isolation is inherited; the validated setting is `REPEATABLE-READ`. Joined checkout locks can contend across stores. There is no automatic deadlock retry. Dedicated checkout-versus-manager-edit and checkout-versus-supplier-receipt races are absent. See [transactions.md](transactions.md) and [testing.md](testing.md).

## Local improvements and remaining recommendations

**C. Changes made locally:**

- Shortened the README, leading with the system, the owner's confirmed technical contributions, architecture, schema, transaction behavior, actual test evidence, and bounded reliability claims.
- Preserved detailed configuration/account instructions in [local-setup.md](local-setup.md) and feature/schema details in [workflows.md](workflows.md), with links from the README. Existing academic deliverables and legitimate team attribution remain intact.
- Added ignore rules for local backup/dump directories, compressed SQL exports, and SQLite files while keeping the tracked SQL visible.
- Removed only a dangling source-map comment from vendored Bootstrap CSS; the absent map caused a development-tools lookup to a nonexistent file. CSS rules and Bootstrap licensing are unchanged.
- Added this audit and linked current verification from the testing guide. No backend, schema, dependency, test assertion, or CI behavior was changed.

The owner authorized publication after receiving the Gmail metadata finding and confirming the permissions above. His personal technical contribution statement is recorded; other members' names and contributions can be included accurately when supplied. Keep course requirements/submission documents out of the landing-page narrative. Recheck this audit if code, data, history, or permissions change.

## Reproducibility and validation

**D. Results observed on December 8, 2026:** The complete local suite was rerun successfully immediately before the publication commit: 135 unit/mocked tests and 74 real-MySQL tests, including all 19 concurrent-request cases, with no failures. Ruff, JavaScript syntax, and dependency checks passed again. Schema inspection and migration checks below were also verified during the earlier audit on the same date.

A new temporary Python 3.14.5 virtual environment outside the repository installed `requirements-dev.txt` successfully. Runtime dependencies are pinned directly; transitive packages are not locked. MySQL ran in the checked-in Compose service under the isolated `retail-public-audit` project, with generated credentials, a localhost-only port, and tmpfs storage. No local `.env` or development database was used. The audit's container/network were removed afterward.

| Check | Result |
| --- | --- |
| Clean dependency install and `python -m pip check` | Passed; no broken requirements |
| `python -m ruff check .` | Passed; configured syntax/undefined-name/correctness subset, not full style/security lint |
| `node --check static/app.js` | Passed |
| `python -m unittest discover -s tests -v` | 209 discovered: **135 passed**, 74 intentional opt-in MySQL skips; no failures/errors |
| `python scripts/run_mysql_tests.py` | **74 passed**, no failures/errors/skips, including **19 concurrent-request tests** |
| MySQL configuration | **8.4.13**, `REPEATABLE-READ`, strict transactional mode and `ONLY_FULL_GROUP_BY` |
| Fresh initialization and constraint inspection | **14 InnoDB tables**, **14 primary keys**, **18 foreign keys**, **9 UNIQUE constraints**, **9 CHECK constraints** |
| Additive migration rerun | Passed twice on the initialized isolated schema |
| Nonempty initialization guard | Correctly refused the nonempty test schema |
| Hosted GitHub Actions | Successful baseline run, including lint, JavaScript, both suites, MySQL startup and teardown; see link below |
| Gitleaks history and current-file scans | v8.30.1: **no leaks found** in either mode |
| YAML syntax | Compose and GitHub Actions YAML parsed successfully |
| Local Markdown links and anchors | **65 checked** for the publication changes, all passed |
| Conflict-marker search | No markers in tracked or proposed release files |
| `git diff --check` | Passed |
| Release scope | Nine reviewed changed/new files listed below; one normal release commit and push authorized |

The baseline [GitHub Actions run](https://github.com/karthik-35/retail-auto-parts-system/actions/runs/47443898393) completed successfully on December 4 for `0f15230`. Publication is gated on a new successful run for the release commit; see the [workflow runs](https://github.com/karthik-35/retail-auto-parts-system/actions/workflows/ci.yml) for the published commit's result. [Detailed setup](local-setup.md) covers required variables, account commands, MySQL permissions, initialization/migration, and demo settings. [Docker test instructions](testing.md#disposable-mysql-with-docker) provision a test server; Compose does not launch the application.

Integration tests create only a random test schema; a persistent test server retains it, while the audit's tmpfs database disappeared with its container. Initialization DDL is not transactionally reversible. No test was disabled, weakened, or replaced to obtain a pass.

Reviewed release changes: `.gitignore`, `README.md`, `docs/testing.md`, `docs/phase-iii-report.md`, `docs/engineering-review.md`, `static/vendor/bootstrap.min.css`, and new `docs/local-setup.md`, `docs/workflows.md`, `docs/public-release-audit.md`. Ignored local environments/caches remain excluded from the release surface. No application logic or tests were changed for this release. The complete local rerun passed before the release commit; a successful hosted run for that commit is required before changing visibility.

## License and portfolio presentation

No project-wide license exists. **The owner expressly directed that no open-source license or additional reuse permission be added for this publication.** Source is viewable, while third-party components retain their own licensing terms. The separate [Bootstrap MIT license](../static/vendor/BOOTSTRAP-LICENSE) is preserved; it is not a license for the application.

**E. Recommended GitHub description:**

Flask/MySQL retail ordering backend with atomic checkout, inventory consistency, idempotent requests, and real-database concurrency tests.

**F. Recommended GitHub topics:**

`python`, `flask`, `mysql`, `sql`, `relational-database`, `backend`, `database-transactions`, `inventory-management`, `idempotency`, `concurrency`, `integration-testing`, `github-actions`

**G. Pin recommendation: YES.** The strongest portfolio evidence is the combination of explicit transaction design, real SQL constraints, rollback tests after writes, and concurrent-request tests. It is a credible backend/database project when personal contributions are explained accurately. Describe it as a team project with tested local reliability properties; avoid production-scale or distributed-systems claims.
