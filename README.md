# Retail Auto Parts System

A university Database Systems project built with Python, Flask, MySQL/InnoDB, Jinja HTML, Bootstrap 5, CSS, and JavaScript. It extends the original shopping application and preserves its route names and transactional checkout. Local URL: **http://127.0.0.1:5001**.

No Phase III assignment/rubric file was present in this repository. The implementation follows the requested features and the inspected database schema; compare your course handout with the feature list before submission.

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
- Manager dashboard: summaries, all orders including cancelled ones, order details/status updates, return approval/rejection, add/edit products, stock by store with stale-update detection, and customer/supplier directories.
- Parameterized SQL values, short-lived database connections, server-side validation, generic database-error pages, CSRF on all POSTs, local login throttling, and secure cookie defaults.

## Existing local installation

Keep your existing `.env` and database. Do **not** re-import the schema or seed data.

```sh
cd /path/to/retail-auto-parts
source .venv/bin/activate
python -m pip install -r requirements.txt
flask --app app migrate
python app.py
```

The additive checkout-token migration was already applied to the development database during this implementation. Running `migrate` again is harmless for the documented table definition. `python app.py` binds to `127.0.0.1:5001`; debug mode is off by default. To reload automatically during local development:

```sh
flask --app app run --host 127.0.0.1 --port 5001 --debug
```

Stop the previously running project server with Ctrl-C before starting another. To diagnose a stale server, inspect `lsof -nP -iTCP:5001 -sTCP:LISTEN` and check that its working directory is this repository. A reloader normally has a parent and a child process; that does not itself indicate two application copies.

## Fresh installation

Python 3.11+ and MySQL 8.0.16+ with enforced CHECK constraints and InnoDB are expected. Development was verified on Python 3.14 and the local MySQL server. The three direct dependencies are pinned in `requirements.txt`; the existing virtual environment was preserved.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Create an **empty** schema named `retail_auto_parts` in MySQL Workbench, using `utf8mb4`. Configure a local MySQL account with access to that schema. Then copy `.env.example` to `.env` only if `.env` does not already exist and fill in your own settings. Generate the Flask secret locally, for example:

```sh
python -c 'import secrets; print(secrets.token_hex(32))'
```

Store that value only in `.env`. Never paste it into source code, screenshots, issues, or commits.

```sh
flask --app app init-empty-db
python app.py
```

`init-empty-db` refuses any non-empty schema. It imports the schema snapshot, applies the additive migration, and inserts synthetic demo rows. Demo and manager passwords start disabled. DDL is not transactional in MySQL: if initialization fails, inspect the new schema; do not attempt to reset an existing database.

| Variable | Purpose |
| --- | --- |
| `FLASK_SECRET_KEY` | Required random Flask session-signing secret |
| `MYSQL_HOST`, `MYSQL_PORT` | MySQL host and port (normally `127.0.0.1:3306`) |
| `MYSQL_USER`, `MYSQL_PASSWORD` | Local MySQL credentials |
| `MYSQL_DATABASE` | Existing or newly created schema |
| `DEMO_MODE` | `true` keeps the shared customer 1 demo workflow; `false` requires customer sign-in |
| `STORE_ID` | Store used by the customer catalog/checkout; defaults to 1 |
| `FLASK_DEBUG` | Defaults to `false`; use debug only for local development |
| `SESSION_COOKIE_SECURE` | Enable for HTTPS; leave false for local HTTP |

`.env`, `.venv`, Python caches, logs, OS metadata, and credential files are excluded by `.gitignore`.

## Account and admin setup

The existing local account passwords were not changed. Their stored formats were not compatible with Werkzeug's supported `scrypt:` / `pbkdf2:` hashes, so they are deliberately rejected by the login form. Enable an existing account with a password you choose at the hidden terminal prompt:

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

Visit `/login` and choose Customer or Manager. `/admin/` requires an employee with role `Manager` or `Admin` (case-insensitive). `Staff`, customers, and anonymous users cannot access admin reads or writes. There are no hardcoded admin credentials or public role-assignment controls.

With `DEMO_MODE=true`, anonymous customer activity is shared under customer 1. A signed-in customer always uses their own ID; managers must sign out and use a customer account to shop. Disable demo mode for separated customer accounts. Before any deployment beyond localhost, use HTTPS, turn off debugging/demo mode, use a production WSGI server, and use a shared login rate-limit store. The included rate limit is in memory, per process, intended for the local course demo.

## Customer returns

Customer returns use the **existing `customer_returns` table**. No schema migration, account changes, dependency installation, or payment changes are required for this feature.

1. Sign in as a customer, open **My Orders → order details → Manage item returns**, and choose an item, quantity, and reason (1–255 characters). Demo shopping still works, but requesting or viewing returns requires a customer login even when `DEMO_MODE=true`.
2. Orders in `SHIPPED` or `DELIVERED` status are eligible. There is no invented return deadline or product-condition restriction; the project has no configured return-window policy.
3. **My Returns** shows only that customer's requests. Each purchased item can have one pending request at a time. Requested, approved, and completed quantities count toward the purchased quantity; rejected quantities become eligible again. Partial returns may be requested later for the remaining units.
4. Managers open **Admin → Returns**, which defaults to pending requests. They can filter all statuses, inspect the order/reason, and approve or reject. Approval should happen after verifying that returned units can be restocked. Staff and customer accounts cannot review returns.
5. Approval changes `REQUESTED → APPROVED` and restores the exact quantity to the order's **original store**, in the same transaction. Rejection changes `REQUESTED → REJECTED` without changing inventory. Reviewed requests cannot be reversed or approved again. Existing `COMPLETED` rows remain historical, terminal records and consume the return allowance; the application does not restock them retroactively.

Both requests and reviews lock the parent order before locking item/return rows. Approval rechecks the purchased quantity against already approved/completed returns, including legacy requests created outside the UI. Missing inventory or any database error rolls back the entire decision. Concurrent approvals or an approval/rejection race can commit only one decision. Customer forms carry the latest return ID for that item: once a new request exists, resubmitting the old form is rejected even after the request has been approved or rejected. Reload to create an intentional new request for remaining eligible units.

All changes use CSRF-protected POST forms and parameterized SQL. Returns preserve order statuses, order items, and purchased prices. They **do not issue refunds or change payment records**; this project has a payments table but no implemented refund processor.

## Database design and integrity

[`sql/schema.sql`](sql/schema.sql) is a schema-only snapshot from the original local database. It includes foreign keys, checks, and enum statuses, but no real data or credentials. [`sql/seed.sql`](sql/seed.sql) contains only synthetic fresh-install data. [`sql/README.md`](sql/README.md) documents the migration.

| Tables | Relationships and use |
| --- | --- |
| `stores`, `employees` | Employees belong to stores and have an employee role |
| `customers`, `customer_orders` | Orders belong to a customer and store |
| `suppliers`, `parts` | Parts belong to a supplier; part numbers are unique |
| `inventory` | Composite `(store_id, part_id)` key; non-negative stock/reorder threshold |
| `order_items` | Composite `(order_id, part_id)` key; quantity and historical unit price |
| `payments`, `deliveries` | Related order records; delivery status is synchronized by admin shipping/cancellation |
| `supplier_orders`, `supplier_order_items` | Existing procurement records and purchased supplier items |
| `customer_returns` | Customer return requests reference a purchased order/part pair; manager decisions control restocking |
| `checkout_requests` | **Only added table**: unique checkout token, customer, and optional committed order |

Order transitions are `PLACED → PROCESSING → SHIPPED → DELIVERED`, or `PLACED → CANCELLED`. Cancelled and delivered orders are terminal. Admin and customer cancellations share the stock-restoration routine, with an order lock held until commit. A shipped/delivered delivery also blocks cancellation if its order status is inconsistent. Missing inventory rolls back all restored quantities. Inventory is locked in ascending part order during checkout/cancellation. Admin stock edits verify the displayed count and reorder level before updating.

Checkout records its token and all order/item/inventory writes in one transaction. A duplicate token waits for the first transaction and returns the same order. Keep token rows as long as their orders exist to preserve replay protection. SQL values use placeholders; sorting and static table selections use explicit allowlists.

Customer order details remain accessible to their owner for a known cancelled order URL, with a cancelled notice; the customer history never lists it. Admin history intentionally includes cancelled records. Product prices on existing orders are read from `order_items.unit_price_at_order`, even after the catalog price changes.

The checkout is a course demonstration and **collects no payment**. Payment/refund processing, procurement workflows, email delivery, self-service registration/password recovery, and public deployment are not implemented. Existing tables/data for those areas are preserved. Product removal is omitted to protect historical foreign-key relationships; managers can edit products and set stock to zero.

## Tests

Fast unit/regression suite, with mocked database connections and no development-data writes:

```sh
python -m unittest discover -s tests -v
```

The integration tests are skipped by this command unless explicitly enabled by the isolated runner. To test real MySQL transactions, constraints, joins, commits, and concurrent requests:

```sh
python scripts/run_mysql_tests.py
```

The runner creates a unique `retail_auto_parts_test_<random>` schema, imports synthetic fixtures, and points the test app at it. It requires permission to create a schema. It never uses development records for mutations, never drops tables, and retains the isolated schema for inspection. Each run prints its schema name. Do not set `RUN_MYSQL_TESTS` or point tests at your development schema manually.

Verification completed during implementation:

- 62 unit tests passed; 28 real-MySQL integration tests passed (90 total).
- Checkout created orders/items and deducted stock; price snapshots and totals were correct.
- Two simultaneous checkout POSTs created one order and deducted stock once; competing customers could not oversell the last units.
- Two simultaneous cancellations, including a customer/admin race, restored stock once.
- Missing inventory and reduced stock rolled back multi-table operations.
- Cancelled orders disappeared after redirect and reload, while order/items remained in MySQL.
- Other customers could not view/cancel orders; shipped/delivered orders could not be cancelled.
- Admin authorization, CSRF, valid status transitions, product edits, stock edits, and stale-count protection passed.
- Returns covered login/ownership, shipped/delivered eligibility, invalid/excess quantities, per-item pending limits, stale-form replay, partial returns, and legacy approved/completed quantities.
- Concurrent duplicate return requests created one pending row; concurrent approvals restored stock once; approval/rejection races committed one decision.
- Return approval used the original store, preserved payments, and rolled back on missing inventory or database errors.
- Customer HTTP pages were read against the development database; its five pre-existing cancelled orders were excluded.
- For the returns milestone, fingerprints of all rows in the 14 existing development tables matched before and after testing, including credentials, payments, and the existing return request.
- The stale project server was restarted on port 5001 and the final routes, static assets, and CSRF form markup were checked over HTTP.
- Browser automation was unavailable, so desktop/mobile visual inspection and native confirmation-dialog interaction still need a manual pass.

The test runs created `retail_auto_parts_test_c269da1c8031` and `retail_auto_parts_test_d7f289d78a23`. The returns milestone also created `retail_auto_parts_test_55bee58da8a8`. These schemas contain only synthetic test data and are intentionally retained for inspection.

## Demonstration and screenshots

Use synthetic data or the isolated test schema for order creation/cancellation screenshots. Do not use real customer addresses or credentials in submitted images.

1. Home and catalog: show the shared navigation, product cards, search, stock, filters, and sorting.
2. Cart and checkout: add two products, adjust quantities, save an address, and show the review total.
3. Confirmation and order details: show purchased prices, quantities, and total.
4. My Orders: cancel a newly created **test** order, refresh, and show that it stays hidden. Use Workbench/admin to show its retained `CANCELLED` record and restored stock.
5. Admin: show summaries, all-order audit view, product editing, and store inventory.
6. Returns: sign in as a synthetic customer, request a partial return from a shipped order, then approve it as a manager. Show the status, one-time stock restoration, and rejection of a repeat approval.
7. Check a narrow mobile viewport, keyboard navigation, field labels, validation, and cancellation confirmation. Bootstrap 5.3.3 is vendored locally with its MIT license under `static/vendor/`, so the demo styles work offline.

## Project layout

```text
app.py                 Existing customer routes, cart, checkout, CSRF, error handling
admin.py               Manager-only dashboard and maintenance routes
auth.py                Login/logout, customer context, role checks
orders.py              Shared order reads, stock restoration, status transitions
returns.py             Customer return requests, history, and transactional review
db.py                  MySQL connections and transaction context manager
commands.py            Safe initialization, migration, local account commands
templates/             Shared layout, storefront, account, and admin pages
static/                Application CSS and confirmation/submission JavaScript
sql/                   Schema snapshot, additive migration, synthetic seed
scripts/               Isolated MySQL test runner
tests/                 Mock-based and opt-in MySQL regression tests
```

No remote push is performed by the setup or test commands.
