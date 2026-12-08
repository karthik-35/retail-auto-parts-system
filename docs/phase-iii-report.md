# Retail Auto Parts System Phase III implementation report

CSCE 4350.001 Fundamentals of Database Systems, Fall 2026

The Retail Auto Parts System implements customer shopping and store operations over the team’s MySQL design. Phase III extends the existing Flask application with authentication, transactional workflows, responsive forms, and regression testing. The core application requirements in the project handout are implemented within the previously planned simulated-payment scope. The [requirements matrix](phase-iii-checklist.md) maps each requirement to the application and identifies the remaining submission tasks.

## Report assembly status

This file supplies the implementation, specification revisions, problems/solutions, architecture, and test evidence for the comprehensive report. Attach the team’s **confirmed complete Phase I proposal and Phase II report**, including their diagrams and screenshots, as Appendices A and B. Several local report copies exist; their final submission identity has not been confirmed. Earlier documents are preserved and were not republished to Git.

Appendix C is the [system manual](system-manual.md), together with the [README](../README.md) installation instructions. Appendix D is the complete source archive of the final reviewed Git commit. Appendix E must record actual Phase III contributions, confirmed by each member. The earlier responsibility plan does not establish who completed Phase III work.

## Implementation and technology

The implementation retains Python, Flask, Jinja templates, Bootstrap 5, JavaScript, and MySQL/InnoDB. Development runs locally on macOS with a Python virtual environment, MySQL Workbench, and Git. Flask serves `127.0.0.1:5001`; credentials and the signing secret stay in environment configuration.

The web interface has customer and store modes. Customers register and sign in, save contact details, choose a store, browse/search/filter parts, adjust a cart, review an address and total, place an order, inspect history, cancel eligible orders, request returns, and view payments/delivery tracking. Staff sign in to a read-only view of their assigned store. Managers administer the business across stores.

| Source | Responsibility |
| --- | --- |
| `app.py` | Configuration, shared CSRF/error/cache handling, catalog, cart, checkout, order history and cancellation |
| `db.py` | Short-lived connections and explicit transaction commit/rollback |
| `auth.py`, `customers.py` | Login, roles, customer registration/profile, store selection |
| `orders.py`, `admin.py` | Shared order invariants, fulfillment, products, inventory, directories, manager overview |
| `returns.py` | Customer return eligibility and transactional manager decisions |
| `purchasing.py` | Supplier orders, saved costs, complete receipt and cancellation |
| `payments.py` | Simulated payment attempts, own-customer history and valid manager transitions |
| `management.py` | Personnel/store administration and staff workspace |
| `reporting.py`, `deliveries.py` | Dated parts/personnel reports and delivery planning/tracking |
| `commands.py`, `sql/` | Safe fresh setup, password/account maintenance, schema/seed and additive migration |
| `templates/`, `static/` | Shared responsive Bootstrap UI, local assets, form confirmation/submission behavior |
| `tests/`, `scripts/run_mysql_tests.py` | Unit tests, real-MySQL isolation, concurrent/rollback regressions, rendered-form workflow tests |

## Revisions and clarifications from Phase II

1. **Persistent checkout idempotency.** The 13 original tables are retained. The only added table is `checkout_requests`, linking a unique checkout token to a customer and committed order. This closes the simultaneous/double-submission gap without changing historical orders.
2. **Operational authentication.** Existing password columns now hold supported password hashes for enabled accounts. Placeholder sample hashes are rejected; existing credentials are not reset automatically. Public registration creates customers only. Manager roles are read from MySQL for every admin request.
3. **Personnel removal preserves history.** `Inactive` uses the existing employee-role column. Deactivation removes access instead of physically deleting employees referenced by supplier orders. Staff have assigned-store read access; managers/admins have administrative privileges.
4. **Store scope.** Customer branch selection is a session preference. Every order retains its original store, and later cancellation/return restoration uses that saved store. Adding a store needs no schema change.
5. **Cross-row rules.** Transactions enforce return quantity limits, supplier/part membership at purchase creation, saved order prices, stock sufficiency, allowed transitions, payment attempt rules, and exactly-once restocking. SQL foreign keys/checks complement these rules rather than replacing them.
6. **Payments remain simulated.** The planned `SIMULATED_CARD`/`CASH` methods are preserved. No card details, payment processor, real charges, or automatic refunds were introduced. A manager’s `REFUNDED` action changes the demonstration ledger only.
7. **Reports describe available evidence.** Dated order/purchasing activity is combined with current inventory/personnel status. No historical stock or staffing timeline is claimed because Phase II has no such snapshot tables. Supplier receipts are complete-order operations, consistent with the existing statuses and line schema.
8. **Delivery planning.** The existing delivery date and unique tracking columns now have manager forms and customer-owned views. Order status transitions remain the authority for actual shipment/completion; cancellation uses the shared transactional stock routine.

## Database relationships and integrity

The authoritative column types, keys, constraints, and enums are in [schema.sql](../sql/schema.sql); the single addition is [001_checkout_requests.sql](../sql/001_checkout_requests.sql). The relationship overview below supplements the original Phase II diagrams.

```mermaid
erDiagram
    stores ||--o{ employees : assigns
    stores ||--o{ inventory : stocks
    parts ||--o{ inventory : stocked_at
    suppliers ||--o{ parts : supplies
    customers ||--o{ customer_orders : places
    stores ||--o{ customer_orders : fulfills
    customer_orders ||--o{ order_items : contains
    parts ||--o{ order_items : purchased_as
    customer_orders ||--o{ payments : has_attempts
    customer_orders ||--o| deliveries : has
    order_items ||--o{ customer_returns : permits
    suppliers ||--o{ supplier_orders : receives
    stores ||--o{ supplier_orders : replenishes
    employees o|--o{ supplier_orders : creates
    supplier_orders ||--o{ supplier_order_items : contains
    parts ||--o{ supplier_order_items : replenished_as
    customers ||--o{ checkout_requests : submits
    customer_orders o|--o| checkout_requests : resolves
```

The composite inventory key identifies one part’s stock at one store. Composite customer/supplier line keys prevent duplicate parts within an order. Customer returns reference an actual purchased `(order_id, part_id)` pair. Payment references and delivery tracking numbers have unique constraints; deliveries also have a unique order ID. Quantities and monetary values have schema checks, with stricter business validation in the application.

The Phase II normalization reasoning is retained: entity details stay with their entities; junction attributes depend on complete composite keys; independent item/payment collections remain separate. Historical unit prices and shipping addresses are intentional transaction snapshots. `checkout_requests` has a token primary key and a unique optional order reference; it does not duplicate customer or order descriptive attributes. Broader BCNF/4NF assertions depend on the business dependencies documented in Phase II, not simply on passing application tests.

Multi-table writes commit together or roll back. Checkout locks stock in sorted part order and checks available quantities and reviewed prices. Customer/admin cancellation, return review, delivery edits, and payment decisions take the parent customer-order lock before related records. Supplier receipt locks its purchase order and adds all stock lines in a deterministic order. Role changes serialize employee records so managers cannot concurrently remove the last manager. UI hidden values help detect stale forms; server-side ownership, roles, SQL parameters, and database locks enforce authority and consistency.

## Problems encountered and solutions

| Problem | Solution and reason |
| --- | --- |
| Cancelled orders remained visible | Filter `CANCELLED` in the customer history SQL, commit before redirect, retain audit rows, use no-store responses and back/forward-cache refresh behavior |
| Duplicate checkout or cancellation could corrupt stock | Persist a checkout token and use parent/stock row locks; concurrent tests verify one order/deduction/restoration |
| Changed stock/prices between browsing and submission | Recheck locked stock and reviewed prices; roll back the whole checkout and require fresh review |
| Demo-only accounts and fixed-store shopping left requirements incomplete | Add customer signup/profile and per-session store selection over existing columns; save the chosen store on orders |
| Employee removal could break purchase history | Deactivate accounts and recheck database roles rather than deleting referenced employees |
| Repeated returns, receipts, or payment submissions | Lock parent records, validate permitted states/quantities, and reject stale creation/review forms |
| Inventory or database failure halfway through an operation | Roll back all lines and status changes; regression tests induce actual constraint failures in isolated schemas |
| Report values could multiply across payment attempts | Aggregate line facts before joins; report tests include multiple historical attempts and saved-price changes |
| New report SQL used a MySQL reserved alias | Real-MySQL tests caught the syntax error; renamed the alias and reran all tests |
| Python accepted ISO week dates that calendar inputs cannot display | Require canonical `YYYY-MM-DD` dates and add unit/MySQL regression cases for both report and delivery forms |
| Delivery planning could race with cancellation | Share the customer-order lock and reject terminal/stale records, preserving cancellation and stock invariants |
| Existing server could serve stale code | Confirm the listening process’s project directory, restart that server, and verify port 5001 routes over HTTP |
| Testing risked existing course data | Generate separate MySQL schemas and synthetic accounts/orders; compare all development-table row fingerprints before/after |

## Test evidence

Final verification on November 6, 2026: **133 unit tests and 74 isolated MySQL integration tests passed (207 total)**. Unit discovery intentionally skips integration cases; the isolated runner executes them separately with real InnoDB transactions and constraints. The final regression schema was `retail_auto_parts_test_656a99ceb102`; it remains available for inspection. The earlier delivery-feature schema `retail_auto_parts_test_49a0b72b4ecb` was also used for the headless browser checks.

Coverage includes customer/manager login and ownership, CSRF on every POST route, revoked roles, signup/profile uniqueness, multi-store inventory, checkout replay/overselling/price changes, cancellation, returns, supplier receipts, payment attempts/transitions, personnel deactivation, concurrent store creation, report date/store boundaries and join accuracy, delivery tracking uniqueness, stale updates, and delivery/cancellation races. Rendered HTML form tests verify the actual field names, hidden tokens, selected values and links through a complete customer/manager workflow.

An additional headless Chrome pass used only synthetic data and a separate local server. It exercised real browser registration/login, store-switch and fulfillment dialogs, cart/checkout JavaScript, default address reuse, delivery planning, and customer tracking. Sixteen customer/manager pages passed at three widths (1365/390/320 pixels), with no document overflow or JavaScript exceptions. Six desktop/mobile screenshots were reviewed. This is automated browser evidence; manual accessibility, alternate browsers, back/forward behavior and presentation rehearsal remain separate tasks.

Ten live, read-only HTTP checks passed on `127.0.0.1:5001`. All 14 development tables matched their original row fingerprints after implementation/testing. No real records, credentials, or schema definitions were changed during this assignment review. Git milestones were reviewed, tested, committed separately, and pushed without rewriting history.

## Submission and contributions

Use [the demonstration checklist](demonstration.md) to rehearse the PPT/Zoom demonstration and capture sanitized evidence. Each member must follow the handout’s individual Canvas submission instruction. The final report needs the complete confirmed earlier reports and the team’s actual Phase III contribution statement.

For each member, record: name, completed Phase III work, relevant files/commits/tests, demonstration responsibility, and confirmation by that member. Do not copy planned Phase I responsibilities as if they were verified Phase III accomplishments. The complete team roster and other members' contribution statements remain to be added; the repository owner's own statement is recorded below.

Generate the source appendix from the reviewed commit with `git archive`; do not zip the entire working directory. The archive should contain application code, templates/static assets, SQL, tests, documentation, requirements and `.env.example`, with no `.env`, virtual environment, logs, caches or database exports.

### Technical contribution statement

Karthik (`karthik-35`) confirmed on December 8, 2026 that he personally implemented the substantial technical components below across the project. This statement records his completed work, rather than inferring it from a planned responsibility list or Git author metadata. The overall project remains a university team project, and other members retain credit for their contributions.

| Personal technical contribution | Relevant implementation and evidence |
| --- | --- |
| MySQL relational schema and database setup | `sql/schema.sql`, `sql/001_checkout_requests.sql`, `sql/seed.sql`, `commands.py`, `db.py` |
| Flask backend/API implementation | `app.py` and the workflow blueprints; HTML routes and the `GET /parts` JSON endpoint |
| Transactional checkout, inventory consistency, rollback/error handling, and idempotent requests | `app.py`, `orders.py`, `db.py`, and the checkout-token migration; transaction boundaries documented in `docs/transactions.md` |
| Concurrency/race-condition testing, unit tests, and real-MySQL integration tests | `tests/`, including `tests/test_mysql.py`, and `scripts/run_mysql_tests.py` |
| CI and reproducibility improvements | `.github/workflows/ci.yml`, `compose.yaml`, dependency/check configuration, and the isolated MySQL runner |
| Documentation and setup improvements | `README.md`, `docs/`, `.env.example`, and SQL setup instructions |

This contribution statement does not claim exclusive ownership of the project. Separately, on December 8, 2026, the repository owner confirmed teammate agreement to public release and course permission for public source publication without additional restrictions. At the owner's direction, the application remains without a project-wide open-source license; third-party attribution and licenses are preserved.
