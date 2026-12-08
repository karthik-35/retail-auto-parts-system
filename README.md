# Retail Auto Parts System

A Flask/MySQL retail ordering system built as part of a university team database project. Customers shop across stores; managers receive supplier stock, fulfill orders, review returns, and maintain a simulated payment ledger.

**Engineering focus:** atomic checkout, inventory consistency, relational integrity, and tested concurrent requests.

**Stack:** Python · Flask · MySQL/InnoDB · explicit SQL · Jinja · Bootstrap · JavaScript.

## My technical contributions

Within this team/course project, I (`karthik-35`) implemented substantial technical components:

- MySQL relational schema, database setup, and Flask backend/API.
- Transactional checkout, inventory consistency, rollback/error handling, and idempotent request handling.
- Concurrency/race-condition tests, unit tests, and real-MySQL integration tests.
- CI, reproducibility, documentation, and local setup improvements.

These are my technical contributions to the overall team project; the project itself was a team effort.

## Backend and database

```text
Browser forms / GET /parts JSON
    → Flask routes, authentication, CSRF, and workflow blueprints
    → parameterized SQL on short-lived connections
    → MySQL / InnoDB transactions and constraints
```

The backend serves HTML plus a small catalog JSON endpoint; routes and SQL share workflow modules. Customers, employees, stores, suppliers, and parts connect to customer/supplier orders, inventory, payments, deliveries, and returns across **14 tables**.

- Composite inventory and order-line keys identify stock per store and products per order. Foreign keys prevent orphaned records; CHECK constraints reject invalid quantities, stock, and prices.
- Purchased unit prices and shipping addresses are saved with the order, so later catalog/profile edits preserve past totals and destinations.
- Customer-owned queries, database-backed manager-role checks, password hashes, and CSRF-protected writes enforce access boundaries.

See the [schema and migration](sql/README.md), [relationships and workflows](docs/workflows.md#database-design-and-integrity), and [implementation review](docs/engineering-review.md).

## Transactional checkout

`POST /checkout/place-order` validates the signed-session review token, cart, address, and demo payment method, then uses **one database transaction**:

1. Reserve a unique checkout token; a simultaneous duplicate waits and reuses the committed order.
2. Read inventory/products with `FOR UPDATE` in ascending part-ID order; recheck stock and reviewed prices.
3. Insert the order and historical-price lines, deduct stock with guarded updates, insert a pending demo payment, and link the token to the order.
4. Commit everything before clearing the cart. Expected validation/database failures roll back all checkout writes and retain the cart for retry.

Cancellation, return review, and supplier receipt lock their parent order before applying stock/status changes. Inventory edits reject stale displayed counts. Idempotency is scoped to the same checkout token; different tokens can create separate purchases.

Real MySQL tests cover competing buyers, duplicate submissions, one-time stock restoration/receipt, and rollback after an actual payment-reference constraint failure. Request-start barriers exercise specific races; they do not prove every interleaving or distributed exactly-once behavior. Isolation is inherited from MySQL; there is no automatic deadlock retry. See [transaction boundaries](docs/transactions.md).

## Tests and CI

Local release audit on **December 8, 2026**: **135 unit/mocked tests + 74 real-MySQL tests passed**, including **19 concurrent-request cases**, using a clean Python 3.14.5 environment and disposable MySQL 8.4.13.

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
python -m ruff check .
node --check static/app.js
python scripts/run_mysql_tests.py
```

Run from an activated virtual environment. Fast discovery intentionally skips the 74 opt-in MySQL cases; the isolated runner executes them separately against a generated synthetic schema and needs test-server credentials with CREATE DATABASE permission. Node is needed only for the JavaScript syntax check.

The [CI workflow](.github/workflows/ci.yml) installs dependencies, checks lint/JavaScript, and runs both test modes with disposable MySQL 8.4. [Testing instructions](docs/testing.md) include Docker setup and named regressions. The real-database suite exercises rendered forms through Flask's test client; browser JavaScript execution is not covered by a checked-in suite.

See the [GitHub Actions runs](https://github.com/karthik-35/retail-auto-parts-system/actions/workflows/ci.yml) for verification of published commits.

## Fresh installation

Requires **Python 3.11+** and a local **MySQL 8.0.16+** server with InnoDB and enforced CHECK constraints; verification uses MySQL 8.4 LTS. There is no frontend build or Node dependency installation.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
# Only if .env does not already exist:
cp -n .env.example .env
python -c 'import secrets; print(secrets.token_hex(32))'
```

Put the generated value in `.env` as `FLASK_SECRET_KEY`. Replace the MySQL placeholders with your own local account settings (`MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DATABASE`). Keep `.env` private; the example contains no working credentials. Provision a new **empty** schema using your local MySQL administrator:

```sql
CREATE DATABASE retail_auto_parts CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
```

The configured account needs DDL/read/write access for initialization. Then:

```sh
flask --app app init-empty-db
python app.py
```

Open **http://127.0.0.1:5001**. Initialization imports the schema, additive migration, and synthetic seed; it refuses nonempty schemas. MySQL DDL is not transactional, so inspect a failed initialization before retrying. Demo customer `demo` and employee `manager` start with disabled passwords. Enable them with hidden terminal prompts:

```sh
flask --app app set-password --account customer --username demo
flask --app app set-password --account employee --username manager
```

Passwords must be 12–1024 characters. Sign in at `/login`; manager pages are under `/admin/`. Anonymous shopping shares customer 1 when `DEMO_MODE=true`; set it to `false` for separate authenticated customer accounts. `STORE_ID` defaults to 1. Debugging and secure-cookie mode default to false for local HTTP.

For an existing installation, keep `.env` and data, run `flask --app app migrate`, and never reseed. See [complete configuration and account setup](docs/local-setup.md), [system manual](docs/system-manual.md), and [Docker testing](docs/testing.md#disposable-mysql-with-docker). Compose supplies a disposable test database, not an application deployment.

## Scope and limitations

Payments are simulated: no card data, real charges, or refunds. This is a local demonstration with per-process login throttling, no performance/scale benchmarks, and no production deployment configuration. Before exposing a running service, disable demo/debug mode and configure HTTPS, a production WSGI server, and shared rate limiting. Publishing source alone does not deploy the app.

Core files: [checkout and storefront](app.py), [shared order transitions](orders.py), [connections and transactions](db.py), [supplier receipt](purchasing.py), [returns](returns.py), [payments](payments.py), [SQL](sql/), and [tests](tests/). [Workflow details](docs/workflows.md) cover accounts, personnel, reporting, delivery, purchasing, and demonstration steps.

## Academic context and attribution

Built as part of the **CSCE 4350.001 Database Systems team project, Fall 2026**. My implementation work is summarized [above](#my-technical-contributions) and mapped to source files in the [contribution statement](docs/phase-iii-report.md#technical-contribution-statement). Other team members retain credit for their contributions to the overall project.

The [implementation report and contribution instructions](docs/phase-iii-report.md#submission-and-contributions), [course requirements review](docs/phase-iii-checklist.md), and [demonstration guide](docs/demonstration.md) preserve academic context. The repository owner confirmed teammate agreement to public release and course permission for public source publication without additional restrictions on December 8, 2026; see the [public release audit](docs/public-release-audit.md).

Source is published for viewing. No project-wide open-source license or additional reuse permission is granted. Third-party components retain their own licenses, including the vendored [Bootstrap MIT license](static/vendor/BOOTSTRAP-LICENSE).
