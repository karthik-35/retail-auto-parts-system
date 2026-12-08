# Testing and reproducibility

Runtime dependencies are pinned directly in `requirements.txt`; `requirements-dev.txt` adds the correctness linter. Neither is a complete transitive dependency lock. Use a virtual environment from the repository root:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pip check
python -m ruff check .
node --check static/app.js
python -m unittest discover -s tests -v
```

Ruff checks syntax/undefined-name and selected correctness rules (`E9`, `F63`, `F7`, `F82`), not full style compliance. Node is needed only for the JavaScript syntax check. There is no frontend package manifest, lockfile, separate frontend server, lint configuration, or production build pipeline. Flask renders Jinja and serves checked-in CSS/JavaScript/Bootstrap; the real-MySQL workflow exercises template rendering.

## Suite classification

| Files | Classification and limits |
| --- | --- |
| `test_auth_admin.py`, `test_customers.py`, `test_deliveries.py`, `test_management.py`, `test_orders.py`, `test_payments.py`, `test_purchasing.py`, `test_reporting.py`, `test_returns.py`, `test_shopping.py` | Pure unit checks and Flask/request integration with mocked database connections; SQL arguments, authorization, validation, responses, password behavior, and commit/rollback calls. Mocks do not prove transaction or lock behavior. |
| `test_mysql.py` | Real MySQL integration, concurrent request tests, and rendered-form application workflow. Uses the actual schema, connector, SQL, and application routes. A test substitutes the payment reference generator to cause a real unique-constraint failure; the database itself is not mocked. |
| `html_forms.py` | HTML parsing/submission helper for Flask's test client, not a browser or test suite. |

Ordinary discovery intentionally reports the opt-in MySQL cases as skipped. Run them through the isolated runner instead of setting `RUN_MYSQL_TESTS` yourself. There is no checked-in browser/JavaScript execution suite. Historical course browser checks used a separate temporary harness and are not reproducible from this repository.

## Disposable MySQL with Docker

Requires Docker Engine/Desktop with Compose v2. The checked-in service uses MySQL **8.4 LTS**, an authenticated health check, and a localhost-only port. Its password is required and has no committed default. Data lives in container tmpfs; stopping/removing the service discards the synthetic test databases.

Use a dedicated shell so the exported test credentials do not affect a later application session:

```sh
source .venv/bin/activate
export MYSQL_TEST_PASSWORD="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export MYSQL_HOST=127.0.0.1
export MYSQL_PORT=3307
export MYSQL_USER=root
export MYSQL_PASSWORD="$MYSQL_TEST_PASSWORD"
docker compose up -d --wait --wait-timeout 180
python scripts/run_mysql_tests.py
docker compose down
unset MYSQL_TEST_PASSWORD MYSQL_HOST MYSQL_PORT MYSQL_USER MYSQL_PASSWORD
```

The root account is for this disposable local test container only, allowing the runner to create isolated schemas. Never point these instructions at a shared or production server. Port 3307 must be free. The `8.4` image tag follows the LTS patch series rather than a fixed digest. The CI workflow uses the same Compose service and generates/masks its credentials for each run; it needs no repository secrets or production accounts.

## Existing local test server

Alternatively, configure `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, and `MYSQL_PASSWORD` in your shell or ignored `.env`. Use a test account with `CREATE DATABASE`, table DDL, and read/write permissions for generated `retail_auto_parts_test_*` schemas:

```sh
python scripts/run_mysql_tests.py
```

The runner generates a schema name, imports `schema.sql`, `001_checkout_requests.sql`, and `seed.sql` through `init-empty-db`, then sets the application to that schema. It ignores the development `MYSQL_DATABASE` for test mutations. The test class verifies both the generated schema naming pattern and application configuration before setup. A temporary Flask signing secret is generated if none is configured.

The runner retains the schema for inspection and performs no automatic drop. With a persistent server, test schemas accumulate; remove only confirmed disposable schemas manually. Within the Docker service they disappear when the container stops. Initialization DDL is not transactional: a failure may leave a partly initialized isolated schema, which should be inspected rather than reused as an application database.

## Representative real-database evidence

All names below refer to methods in [test_mysql.py](../tests/test_mysql.py).

| Invariant | Representative test |
| --- | --- |
| One order/payment/deduction for simultaneous same-token checkout | `test_simultaneous_checkout_creates_one_order_and_one_deduction` |
| Competing buyers cannot oversell the remaining stock | `test_competing_customers_cannot_oversell_last_units` |
| Failure after order/item/stock writes rolls back token and all changes, allowing retry | `test_payment_constraint_failure_rolls_back_entire_checkout` |
| Stock changed since review rejects checkout without a partial order | `test_stock_change_before_checkout_rolls_back_entire_order` |
| Customer and manager cancellation restore once | `test_customer_and_admin_concurrent_cancel_share_single_restore` |
| Missing later inventory rolls back earlier cancellation restores | `test_missing_inventory_during_cancel_rolls_back_other_restorations` |
| Purchased prices survive catalog edits and require a fresh review when changed before purchase | `test_product_edit_does_not_change_ordered_price`, `test_checkout_price_change_rolls_back_and_requires_fresh_review` |
| Ownership, revoked roles, invalid forms, and CSRF | `test_other_customer_cannot_view_or_cancel_order`, `test_revoked_manager_session_loses_all_admin_access`, `test_all_post_routes_reject_missing_and_wrong_csrf` |
| Supplier receipt adds stock once; late-line errors roll back all additions | `test_purchasing_concurrent_receipts_add_inventory_once`, `test_purchasing_multi_line_error_rolls_back_all_stock_and_allows_retry` |
| Independent supplier orders do not lose increments, including new inventory rows | `test_purchasing_different_orders_receive_same_part_without_lost_stock` |
| Return approval restores once; payment and cancellation decisions serialize | `test_returns_concurrent_approvals_restore_stock_once`, `test_payment_cancellation_and_success_race_are_consistent` |
| Complete application workflow through rendered forms and real SQL | `test_end_to_end_accounts_shopping_fulfillment_returns_payments_and_cancellation` |

These cases establish observed outcomes for their fixtures and schedules. They do not benchmark performance, simulate server crashes, prove all interleavings, or test external payment processing. Read [transaction boundaries](transactions.md) before extending a writer.

## Verification record

The December 8 release checks are recorded in [public-release-audit.md](public-release-audit.md); the December 4 implementation assessment is in [engineering-review.md](engineering-review.md). Counts distinguish passed mocked/pure-unit cases from opt-in database cases. Hosted GitHub Actions execution is separate from local verification; the release audit links the observed successful run for the existing source commit.
