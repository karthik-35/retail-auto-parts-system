# Retail Auto Parts System

A retail ordering backend built as part of a university team database project, emphasizing **atomic checkout, inventory consistency, and concurrent request handling**. Customers shop across stores; managers receive supplier stock, fulfill orders, review returns, and maintain a simulated payment ledger.

**Stack:** Python · Flask · MySQL/InnoDB · explicit SQL · Jinja · Bootstrap · JavaScript.

## Engineering highlights

- **One checkout transaction:** the request token, order, historical-price line items, stock deductions, and pending demo payment commit together. A real payment-reference constraint failure tests rollback after earlier writes.
- **Concurrency controls:** locking inventory reads and guarded decrements protect stock; parent-order locks serialize cancellation, return review, and supplier receipt. Real MySQL tests exercise competing buyers and duplicate submissions.
- **Persistent replay protection:** a unique checkout token reuses the committed order for the same request. This is scoped idempotency, not a guarantee against purchases made with different tokens.
- **Relational integrity:** composite inventory/item keys, foreign keys, enforced quantity/price checks, and saved purchase prices preserve relationships and past totals.
- **Authorization:** customer-owned order queries, database-backed manager-role checks, hashed passwords, and CSRF-protected writes.

**Team attribution:** built as part of the CSCE 4350.001 Database Systems team project (Fall 2026). This repository describes the team's system; it does not assign individual implementation ownership. Actual member contributions remain subject to team confirmation; see [academic context and attribution](#academic-context-and-attribution).

## Architecture and checkout

```text
Browser forms / GET /parts JSON
    → Flask routes and auth/CSRF checks
    → workflow modules and parameterized SQL
    → short-lived MySQL connections → InnoDB tables
```

The application is a server-rendered Flask backend with a small catalog JSON endpoint. Blueprints organize manager, purchasing, payments, returns, delivery, and account workflows. Routes and SQL share modules; there is no separate controller/service/model stack.

```text
POST /checkout/place-order
  → validate CSRF, customer context, cart/address, session token, payment method
  → BEGIN → reserve unique checkout token; lock/read its committed result
  → existing order? reuse it; otherwise:
  → SELECT inventory JOIN parts FOR UPDATE in ascending part_id order
  → check availability and reviewed prices
  → insert order + lines with unit_price_at_order; guarded stock decrements
  → insert pending demo payment; link token to order
  → COMMIT → clear cart → redirect to confirmation
```

Expected validation/database failures roll back all checkout writes and retain the cart. [Transaction design](docs/transactions.md) explains lock scope, isolation assumptions, cancellation, receiving, and retry limits.

## Reliability evidence

| Evidence in the repository | What it establishes |
| --- | --- |
| [Unit and mocked database suites](tests/) | Validation, authorization, HTTP/form behavior, and expected commit/rollback calls; these do not prove database transactions |
| [Real MySQL suite](tests/test_mysql.py) | Saved prices, constraints, rollback after writes, duplicate checkout, competing buyers, cancellation races, supplier receipt races, and return/payment workflows |
| [Rendered-form workflow](tests/test_mysql.py) | Application flows through Flask's test client and real SQL; it does not execute browser JavaScript |
| [CI workflow](.github/workflows/ci.yml) | Clean dependency install, correctness lint, JavaScript syntax, and both test modes against disposable MySQL 8.4 LTS |

Local verification on December 4, 2026: **135 unit/mocked tests and 74 real-MySQL tests passed**, including **19 concurrent-request cases**. See the [verification record](docs/engineering-review.md#verification-results) for environment and limits.

Run `python -m unittest discover -s tests -v` for the fast suite and `python scripts/run_mysql_tests.py` for isolated MySQL tests. See [testing instructions and coverage boundaries](docs/testing.md). CI is configured here; a hosted CI result requires running the workflow on GitHub.

**Current limitations:** local demonstration, simulated payments only, shared anonymous customer identity when demo mode is enabled, per-process login throttling, inherited database isolation, no automatic deadlock retry, no scale benchmarks, and no checked-in browser automation. Public deployment is not configured. Race tests exercise specific schedules and invariants; they are not a proof of every concurrent execution.

[Setup](#fresh-installation) · [Tests](#tests) · [Schema](sql/README.md) · [System manual](docs/system-manual.md) · [Engineering review](docs/engineering-review.md)

## Fresh installation

Python 3.11+ and MySQL 8.0.16+ with enforced CHECK constraints and InnoDB are required by the code/schema. The verification environment uses Python 3.14 and MySQL 8.4 LTS. The three direct runtime dependencies are pinned in `requirements.txt`; transitive dependencies are not locked. There is no Node package installation or frontend build step.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Provision a local MySQL server and an account with access to a new **empty** `retail_auto_parts` schema. Workbench or the MySQL CLI can create it:

```sql
CREATE DATABASE retail_auto_parts CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
```

Use your own local account and credentials; none are supplied. The account needs schema DDL permissions for initialization/migration and ordinary read/write permissions to run the application. Then copy `.env.example` to `.env` only if `.env` does not already exist and fill in your own settings. Generate the Flask secret locally, for example:

```sh
python -c 'import secrets; print(secrets.token_hex(32))'
```

Replace the placeholder `FLASK_SECRET_KEY` in `.env` with that value and fill in the MySQL credentials. Do not use the example placeholders as real credentials. Store the secret only in `.env`. Never paste it into source code, screenshots, issues, or commits.

```sh
flask --app app init-empty-db
python app.py
```

Open **http://127.0.0.1:5001**. Flask serves both backend routes and frontend templates/static assets. No separate frontend server is needed. For a disposable test database instead of a native MySQL installation, see [Docker testing](docs/testing.md#disposable-mysql-with-docker).

`init-empty-db` refuses any non-empty schema. It imports the schema snapshot, applies the additive migration, and inserts synthetic demo rows. Demo and manager passwords start disabled. DDL is not transactional in MySQL: if initialization fails, inspect the new schema; do not attempt to reset an existing database.

| Variable | Purpose |
| --- | --- |
| `FLASK_SECRET_KEY` | Required random Flask session-signing secret |
| `MYSQL_HOST`, `MYSQL_PORT` | MySQL host and port (normally `127.0.0.1:3306`) |
| `MYSQL_USER`, `MYSQL_PASSWORD` | Local MySQL credentials |
| `MYSQL_DATABASE` | Existing or newly created schema |
| `DEMO_MODE` | `true` keeps the shared customer 1 demo workflow; `false` requires customer sign-in |
| `STORE_ID` | Default shopping store before a session chooses a location; defaults to 1 |
| `FLASK_DEBUG` | Defaults to `false`; use debug only for local development |
| `SESSION_COOKIE_SECURE` | Enable for HTTPS; leave false for local HTTP |

`.env`, `.venv`, Python caches, logs, OS metadata, and credential files are excluded by `.gitignore`.

## Existing local installation

Keep your existing `.env` and database. Do **not** re-import the schema or seed data.

```sh
cd /path/to/retail-auto-parts-system
source .venv/bin/activate
python -m pip install -r requirements.txt
flask --app app migrate
python app.py
```

Apply the additive checkout-token migration to each existing installation. Running `migrate` again is harmless for the documented table definition; it does not repair incompatible pre-existing tables. `python app.py` binds to `127.0.0.1:5001`; debug mode is off by default. To reload automatically during local development:

```sh
flask --app app run --host 127.0.0.1 --port 5001 --debug
```

Stop the previously running project server with Ctrl-C before starting another. To diagnose a stale server, inspect `lsof -nP -iTCP:5001 -sTCP:LISTEN` and check that its working directory is this repository. A reloader normally has a parent and a child process; that does not itself indicate two application copies.

## Tests

Install development checks and run the mocked/pure-unit suite without MySQL:

```sh
python -m pip install -r requirements-dev.txt
python -m ruff check .
node --check static/app.js
python -m unittest discover -s tests -v
```

Real transaction and concurrency coverage runs separately:

```sh
python scripts/run_mysql_tests.py
```

The MySQL runner creates a unique `retail_auto_parts_test_<random>` schema, initializes the tracked schema/migration/seed, and uses synthetic fixtures only. It requires `CREATE DATABASE` and DDL/read/write permissions on those test schemas, retains them for inspection, and refuses a development schema. It generates a temporary Flask signing secret if none is configured. Never enable `RUN_MYSQL_TESTS` manually against an existing database.

See [testing.md](docs/testing.md) for Docker commands, suite classification, named concurrency/rollback regressions, and verification results. Historical course verification is recorded in the [Phase III report](docs/phase-iii-report.md); its temporary browser harness and screenshots are not included here and are not claimed as reproducible current coverage.

## Features

- Homepage and consistent Home / Shop / Cart / My Orders navigation, responsive layouts, accessible labels, status badges, empty states, and feedback.
- MySQL-backed catalog; search by product name or part number; name/price sorting; new/rebuilt and in-stock filters.
- Session cart with add, increase, decrease, remove, stock checks, and a maximum of 10 units per product. Stock is checked again under locks at checkout.
- Checkout with validated shipping address, saved order prices, atomic inventory deductions, and a persistent idempotency token to prevent simultaneous submissions from creating duplicate orders.
- Order confirmation and customer-scoped details with products, part numbers, quantities, purchased prices, line subtotals, shipping address, and total.
- Customer order history **excludes `CANCELLED` in SQL**. Cancellation commits before redirecting to `/orders`. Dynamic pages use `Cache-Control: no-store`; browser back/forward cache restores trigger a reload.
- Cancellation is a CSRF-protected POST, requires confirmation, checks ownership and `PLACED` status, locks the order, and restores every inventory line in one transaction. Repeated/concurrent attempts cannot restore stock twice. Orders and items remain in MySQL for auditing.
- Customer sign-in and manager sign-in using existing `customers` and `employees` tables and Werkzeug password hashes. Account changes clear the previous cart/session. Manager roles are read from MySQL on every admin request.
- Customer returns: signed-in customers can request eligible quantities from their own shipped/delivered orders, view request history, and track manager decisions.
- Supplier purchase orders: managers select a supplier/store, order parts at agreed unit costs, track status, and receive complete deliveries with one-time inventory additions.
- Demo payments: checkout creates a pending payment atomically, customers see their own history, and managers review statuses and create intentional retries after failed attempts. No money or card information is handled.
- Manager dashboard: summaries, all orders including cancelled ones, order details/status updates, return approval/rejection, add/edit products, stock by store with stale-update detection, and customer/supplier directories.
- Parameterized SQL values, short-lived database connections, server-side validation, generic database-error pages, CSRF on all POSTs, local login throttling, and HttpOnly/SameSite cookies (Secure is opt-in for HTTPS).

## Account and admin setup

Seeded account passwords are disabled. Only supported Werkzeug `scrypt:` / `pbkdf2:` hashes can authenticate; placeholder and plaintext values are rejected. Enable an existing account with a password you choose at the hidden terminal prompt:

```sh
flask --app app set-password --account employee --username YOUR_EXISTING_MANAGER_USERNAME
flask --app app set-password --account customer --username YOUR_EXISTING_CUSTOMER_USERNAME
```

Use the actual username from your database. In a fresh seeded installation these usernames are `manager` and `demo`. Passwords must contain 12–1024 characters. These local commands change only the selected account's hash and preserve its role.

To create an account instead:

```sh
flask --app app create-account --account manager --username YOUR_USERNAME --name "Your Name" --email "you@example.com" --store-id 1
flask --app app create-account --account customer --username CUSTOMER_USERNAME --name "Customer Name" --email "customer@example.com"
```

Visit `/login` and choose Customer or Employee (staff or manager). `/admin/` requires an employee with role `Manager` or `Admin` (case-insensitive). `Staff`, customers, and anonymous users cannot access admin reads or writes. Staff can sign in to their assigned-store workspace. There are no hardcoded admin credentials or public role-assignment controls.

With `DEMO_MODE=true`, anonymous customer activity is shared under customer 1. A signed-in customer always uses their own ID; managers must sign out and use a customer account to shop. Disable demo mode for separated customer accounts. Before any deployment beyond localhost, use HTTPS, turn off debugging/demo mode, use a production WSGI server, and use a shared login rate-limit store. The included rate limit is in memory, per process, intended for the local course demo.

## Customer profiles and store selection

New customers use **Sign in → Create an account** (`/register`). Signup records name, email, optional phone, default address, username, and a password hash. Duplicate usernames/emails are rejected by the existing unique constraints. Customer signup cannot create employees or manager roles.

Signed-in customers edit their own contact details at **My Account** (`/account`). A new checkout can use their saved default address, which remains visible for review and editing. Updating a profile never rewrites a past order’s address, purchased prices, or password.

**Change store** (`/stores`) lists all locations from MySQL. Selecting another store clears the cart and invalidates the checkout review; catalog stock, cart limits, and checkout deductions use that location. Cancellation and returns restore the original order’s store even if the customer later selects another location. The default is `STORE_ID`; the branch choice is per browsing session and is cleared on sign-in/sign-out. The synthetic seed includes two stores.

This feature uses existing tables with no migration. Its passing isolated test schema was `retail_auto_parts_test_68e3b155eaf4`.

## Employee and store administration

Managers use **Admin → Employees** to create employee logins, edit contact details/store assignments/roles, reset a password explicitly, and deactivate employees. Roles are `Staff`, `Manager`, `Admin`, and `Inactive`. Deactivation implements removal from active personnel without deleting employee records referenced by purchase orders. Existing credentials are unchanged unless a manager explicitly supplies a new password. Inactive users cannot sign in, and existing sessions lose store/admin access immediately. Role changes are serialized, rechecked inside the transaction, and reject stale forms; managers cannot remove their own access or leave the system without a manager.

Every active employee can sign in using the Employee account type. Staff land at **Store mode**, a read-only inventory and recent-order view scoped to their database-assigned store. Managers additionally have the full administration workspace. Staff cannot access admin write operations or customer shopping actions.

**Admin → Stores** adds locations and updates store contact details without changing IDs or deleting history. New stores automatically appear in customer store selection, inventory management, and supplier purchasing. Creation rejects concurrent/replayed forms. Use Inventory or receive a supplier order to stock a new location. Fresh installations seed two synthetic stores; existing databases are never reseeded. These features use existing columns and need no migration.

## Parts and employee reports

**Admin → Reports** generates daily, Monday–Sunday weekly, and calendar-month reports for a selected date and store (or all stores). Customer order counts and historical order values are grouped by current status, including cancellations as a separate audit row. Parts show current stock/reorder thresholds plus units and purchased-price values ordered in the selected period, excluding cancelled orders. Employee rows show current store/role and purchase-order activity by placement date; inactive employees remain visible. Employees' purchase counts include all receiving stores, while the store filter selects their current assignment.

Reports are read-only. They do not treat order value as collected revenue, subtract returned quantities, or claim historical stock/personnel snapshots. Payment retries cannot multiply order counts or values because lines are aggregated before joins. Date ranges are inclusive at the start and exclusive at the following day/week/month boundary in the database's local time. Invalid dates/filters return feedback without running report queries. No migration is needed.

## Delivery management

**Admin → Deliveries** lists order dates, customers/stores, order and delivery statuses, expected/actual delivery dates, and the latest demo payment method/status. Cancelled orders remain visible, including those cancelled before a delivery was scheduled. Multiple payment attempts do not duplicate list rows; full payment history remains linked from the delivery page.

Managers open an order to enter an optional expected delivery date and unique tracking number. Planning creates a `PENDING` delivery or updates its details. It locks the parent order and delivery, checks the displayed version, and rolls back on invalid dates, duplicate tracking numbers, or any database error. Concurrent scheduling/cancellation cannot revive a cancelled delivery. These edits do not change inventory or payments.

Use **Order details / status controls** to advance `PLACED → PROCESSING → SHIPPED → DELIVERED`. Shipment and completion set actual dates using the database's current date, preserving the plan and tracking number. Cancelling an eligible placed order cancels its pending delivery in the same stock-restoration transaction. Cancelled and delivered records are read-only. Inconsistent legacy records (for example, a shipped order with no delivery row) are rejected for review rather than inventing historical dates.

Signed-in customers use **My Orders → order details → View delivery progress** to see only their own delivery, destination, dates, and tracking. Demo users must sign in for this account page. All manager writes use CSRF-protected POSTs; existing schema constraints are reused with no migration.

## Customer returns

Customer returns use the **existing `customer_returns` table**. No schema migration, account changes, dependency installation, or payment changes are required for this feature.

1. Sign in as a customer, open **My Orders → order details → Manage item returns**, and choose an item, quantity, and reason (1–255 characters). Demo shopping still works, but requesting or viewing returns requires a customer login even when `DEMO_MODE=true`.
2. Orders in `SHIPPED` or `DELIVERED` status are eligible. There is no invented return deadline or product-condition restriction; the project has no configured return-window policy.
3. **My Returns** shows only that customer's requests. Each purchased item can have one pending request at a time. Requested, approved, and completed quantities count toward the purchased quantity; rejected quantities become eligible again. Partial returns may be requested later for the remaining units.
4. Managers open **Admin → Returns**, which defaults to pending requests. They can filter all statuses, inspect the order/reason, and approve or reject. Approval should happen after verifying that returned units can be restocked. Staff and customer accounts cannot review returns.
5. Approval changes `REQUESTED → APPROVED` and restores the exact quantity to the order's **original store**, in the same transaction. Rejection changes `REQUESTED → REJECTED` without changing inventory. Reviewed requests cannot be reversed or approved again. Existing `COMPLETED` rows remain historical, terminal records and consume the return allowance; the application does not restock them retroactively.

Both requests and reviews lock the parent order before locking item/return rows. Approval rechecks the purchased quantity against already approved/completed returns, including legacy requests created outside the UI. Missing inventory or any database error rolls back the entire decision. Concurrent approvals or an approval/rejection race can commit only one decision. Customer forms carry the latest return ID for that item: once a new request exists, resubmitting the old form is rejected even after the request has been approved or rejected. Reload to create an intentional new request for remaining eligible units.

All changes use CSRF-protected POST forms and parameterized SQL. Returns preserve order statuses, order items, and purchased prices. They **do not issue refunds or change payment records**; this project has a payments table but no implemented refund processor.

## Supplier order management

Open **Admin → Supplier orders**. This feature reuses `supplier_orders` and `supplier_order_items`; no new migration or dependency is required.

1. Choose **Create purchase order**, select a supplier and receiving store, then load that supplier's parts. Check the desired parts and enter quantities and agreed supplier unit costs. Costs are entered explicitly, not inferred from retail prices. A purchase order accepts 1–100 distinct parts, each with a quantity of 1–1,000,000 and a non-negative unit cost with at most two decimal places (maximum 99,999,999.99).
2. Creating an order saves the header and all lines atomically in `PLACED` status. The signed-in manager is recorded as `placed_by_employee_id`; clients cannot choose a different employee. Store/supplier existence and every part's supplier are checked inside the transaction. Inventory does not change at creation.
3. The list supports status filtering. Order details show the supplier, receiving store, creator, date, quantities, saved unit costs, subtotals, and total. Later catalog price/supplier edits do not rewrite the purchase-order cost or prevent receipt of already ordered parts.
4. Choose **Receive complete delivery** only when **all** listed items have arrived. A transaction locks the order, adds each line to the recorded store in ascending part order, and changes `PLACED → RECEIVED`. Existing inventory's reorder levels are preserved; missing stock rows are created with the schema's default reorder level of 5. Repeated/concurrent receipt attempts cannot add stock twice. A failed line or status update rolls back every addition and leaves the order placed for retry.
5. A placed order can instead transition to `CANCELLED`, without altering stock or deleting its header/items. Received and cancelled orders are terminal; a cancellation/receipt race commits only one outcome. Cancelled orders remain visible for auditing.

Creation forms carry the manager's latest purchase-order ID. The transaction locks that employee and checks the ID before inserting, so double submission or replay cannot create a duplicate purchase order. Creating an order in another tab makes an older form stale; load parts again to start an intentional new order. All managers use the existing global manager permissions and can choose any existing store. Customers, anonymous users, and staff cannot access these routes. All writes require CSRF-protected POSTs; receiving and cancellation have confirmation dialogs.

**Scope:** the current schema records complete-order receipt, not partial receipts, delivery tracking numbers, or receipt timestamps. No supplier notifications, supplier payment processing, or external purchasing actions are performed. Record a receipt only after verifying the whole delivery. Existing supplier orders and all other application data are preserved.

## Payment management

Payments reuse the **existing `payments` table** and its `PENDING`, `SUCCESS`, `FAILED`, and `REFUNDED` statuses. No migration, credentials change, processor integration, or automatic backfill is required. This is a **demonstration ledger only**: it never charges cards, collects cash, transfers money, or issues a real refund. There are no card-number/security-code fields or external payment requests.

1. At checkout choose **Simulated card** or **Cash (demo)**. Placing an order inserts one pending payment with a generated `DEMO-…` reference and the exact saved order total, in the same transaction as the order, items, inventory deduction, and checkout token. Amounts and references cannot be supplied by the browser. A duplicate checkout returns the existing order without inserting another payment.
2. Sign in as a customer and open **My Payments**, or **order details → View payment history and status**. Only the signed-in customer's records are available, including attempts for cancelled orders. Demo checkout remains usable, but payment history requires actual customer sign-in even in demo mode.
3. Managers open **Admin → Payments**, filter by status, and select an order. They may change `PENDING → SUCCESS` or `PENDING → FAILED`, and `SUCCESS → REFUNDED`. Marking refunded only changes the demo record; it has no money, stock, or return-request effects. Failed and refunded records are terminal and remain in history. Review each record before confirming its new status.
4. A successful payment must match the full historical order total. A cancelled order cannot gain a successful payment or a new attempt. Another successful or refunded payment blocks duplicate success, including when legacy duplicate rows exist. Existing records are preserved, not repaired or recharged automatically.
5. An order with no payments, or only failed attempts, can receive one new pending attempt from its manager payment page. The amount is computed from `order_items.unit_price_at_order`, not current catalog prices. A mismatched legacy pending record must be marked failed before creating a correct full-total attempt. No partial payments or partial refunds are supported. The existing `DECIMAL(10,2)` amount limits an order payment to $99,999,999.99; checkout rejects larger totals atomically.

Every creation/status change locks the parent order and payment rows in a transaction. The creation form carries the latest payment ID, so concurrent submissions and stale form replays cannot create extra attempts, even after an intervening failure. Status forms include their expected current status; concurrent decisions commit only one outcome. The reference's existing unique constraint is retained. The schema permits multiple historical attempts per order, so these application lock/validation rules must also be followed by any future writer or import tool.

Customer and manager cancellation mark pending payments failed within the cancellation transaction. Successful payments remain successful for explicit manager review; no automatic refund is assumed. The existing fulfillment workflow is preserved and is not blocked on demo payment success. All manager mutations require authorization, POST, CSRF, and a confirmation dialog. Payment pages use `Cache-Control: no-store`.

## Database design and integrity

[`sql/schema.sql`](sql/schema.sql) is a schema-only snapshot from the original local database. It includes foreign keys, checks, and enum statuses, but no real data or credentials. [`sql/seed.sql`](sql/seed.sql) contains only synthetic fresh-install data. [`sql/README.md`](sql/README.md) documents the migration.

| Tables | Relationships and use |
| --- | --- |
| `stores`, `employees` | Employees belong to stores and have an employee role |
| `customers`, `customer_orders` | Orders belong to a customer and store |
| `suppliers`, `parts` | Parts belong to a supplier; part numbers are unique |
| `inventory` | Composite `(store_id, part_id)` key; non-negative stock/reorder threshold |
| `order_items` | Composite `(order_id, part_id)` key; quantity and historical unit price |
| `payments`, `deliveries` | Demo payment attempts/statuses and related deliveries; cancellation fails pending attempts and synchronizes pending deliveries |
| `supplier_orders`, `supplier_order_items` | Manager purchase-order headers and cost snapshots; complete receipts add stock to the recorded store |
| `customer_returns` | Customer return requests reference a purchased order/part pair; manager decisions control restocking |
| `checkout_requests` | **Only added table**: unique checkout token, customer, and optional committed order |

Order transitions are `PLACED → PROCESSING → SHIPPED → DELIVERED`, or `PLACED → CANCELLED`. Cancelled and delivered orders are terminal. Admin and customer cancellations share the stock-restoration routine, with an order lock held until commit. A shipped/delivered delivery also blocks cancellation if its order status is inconsistent. Missing inventory rolls back all restored quantities. Inventory is locked in ascending part order during checkout/cancellation. Admin stock edits verify the displayed count and reorder level before updating.

Checkout records its token and all order/item/inventory/payment writes in one transaction. A duplicate token waits for the first transaction and returns the same order. Keep token rows as long as their orders exist to preserve replay protection. SQL values use placeholders; sorting and static table selections use explicit allowlists.

Checkout also remembers the displayed product prices in the signed session. If a price changes before submission, the entire transaction rolls back and the customer must review the new total with a fresh checkout token. Refreshing a changed price review invalidates the previous form. An invalid address submission preserves the entered draft, removes its checkout token, and hides the place-order form until the address is corrected or the saved address is reviewed again. Known stock shortages appear beside the affected products with a link back to the cart; stock is still rechecked under locks at submission.

Customer order details remain accessible to their owner for a known cancelled order URL, with a cancelled notice; the customer history never lists it. Admin history intentionally includes cancelled records. Product prices on existing orders are read from `order_items.unit_price_at_order`, even after the catalog price changes.

The checkout is a demonstration and **collects no payment**. Real payment/refund processing, supplier payment/notification processing, partial supplier receipts, email delivery, self-service password recovery, and public deployment are not implemented. Existing tables/data for those areas are preserved. Product removal is omitted to protect historical foreign-key relationships; managers can edit products and set stock to zero.

## Demonstration and screenshots

Use synthetic data or the isolated test schema for order creation/cancellation screenshots. Do not use real customer addresses or credentials in submitted images.

1. Home and catalog: show the shared navigation, product cards, search, stock, filters, and sorting.
2. Cart and checkout: add two products, adjust quantities, save an address, and show the review total.
3. Confirmation and order details: show purchased prices, quantities, and total.
4. My Orders: cancel a newly created **test** order, refresh, and show that it stays hidden. Use Workbench/admin to show its retained `CANCELLED` record and restored stock.
5. Admin: show summaries, all-order audit view, product editing, and store inventory.
6. Returns: sign in as a synthetic customer, request a partial return from a shipped order, then approve it as a manager. Show the status, one-time stock restoration, and rejection of a repeat approval.
7. Supplier orders: create a synthetic purchase order, show its stored costs, receive the complete delivery, verify inventory at the chosen store, and confirm a repeat receipt leaves stock unchanged.
8. Payments: place a synthetic order with a demo method, view its pending payment as the customer, and mark it successful as a manager. Demonstrate failed-attempt retries and demo refunded status without collecting card data or money.
9. Check a narrow mobile viewport, keyboard navigation, field labels, validation, and cancellation confirmation. Bootstrap 5.3.3 is vendored locally with its MIT license under `static/vendor/`, so the demo styles work offline.

## Project layout

```text
.github/workflows/ci.yml  Dependency, lint, mocked, and real-MySQL checks
app.py                   Customer routes, cart, checkout, CSRF, error handling
auth.py                  Login/logout, customer context, role checks
admin.py                 Manager dashboard, product/inventory/order routes
customers.py             Signup, profiles, and store selection
management.py            Employee/store administration and staff workspace
orders.py                Shared order reads, cancellation, status transitions
returns.py               Return requests and transactional review
purchasing.py            Supplier orders and atomic whole-order receiving
payments.py              Simulated payment ledger and attempt/status rules
deliveries.py            Delivery scheduling and customer tracking
reporting.py             Dated parts, order, and employee reports
db.py                    Connections and transaction context manager
commands.py              Initialization, migration, local account commands
sql/                     Schema, additive migration, synthetic seed
tests/                   Pure-unit, mocked database, and real-MySQL tests
scripts/run_mysql_tests.py  Isolated schema initialization and test runner
templates/               Jinja storefront, account, staff, and admin pages
static/                  CSS/JavaScript and vendored Bootstrap with license
docs/                    Engineering notes, testing, and academic deliverables
compose.yaml             Disposable MySQL 8.4 test service
requirements*.txt        Pinned direct runtime/development dependencies
pyproject.toml           Python correctness lint configuration
```

## Academic context and attribution

Built as part of a team university Database Systems project, **CSCE 4350.001, Fall 2026**. The original project and relational schema form the foundation for the workflows described here. Available Git history records commits under one author identity; that does not establish sole authorship or who completed each team component. Do not infer individual ownership from this README or assign earlier planned responsibilities as completed work.

The existing [implementation report](docs/phase-iii-report.md#submission-and-contributions) requires each member's actual work and supporting evidence to be confirmed. No confirmed per-member contribution roster is present in the tracked materials. Obtain team confirmation and verify course publication rules before making the source public.

Academic materials remain available: [requirements checklist](docs/phase-iii-checklist.md), [system manual](docs/system-manual.md), [implementation report](docs/phase-iii-report.md), and [demonstration/submission guide](docs/demonstration.md). These preserve course requirements, report assembly status, and submission responsibilities. This portfolio presentation does not claim those deliverables have been submitted or that contribution verification is complete.
