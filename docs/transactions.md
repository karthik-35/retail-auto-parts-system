# Transaction design and boundaries

This documents the implemented Flask/MySQL system. It describes application invariants, not a claim of distributed exactly-once execution or production readiness.

## Checkout: one connection, one transaction

The implementation is `place_demo_order` in [app.py](../app.py).

1. Global hooks enforce CSRF and customer context. Identity comes from the signed session; when `DEMO_MODE=true`, anonymous shopping deliberately uses customer 1. Employee sessions cannot shop as customers. Cart shape, quantity limits, address length, session/form token agreement, and payment method are validated before starting the transaction.
2. `start_transaction()` runs before any write. An insert/upsert of `checkout_requests.token` acquires the unique-key lock; a subsequent `SELECT ... FOR UPDATE` reads the token's customer and order. A duplicate waits for the first transaction and reuses its committed order. A mismatched owner is rejected.
3. Each requested `(store_id, part_id)` is read through `inventory JOIN parts ... FOR UPDATE`, in ascending part-ID order. The transaction checks the latest locked stock and compares the product price with the review snapshot in the signed session. Earlier cart/catalog reads are advisory; they never authorize the stock deduction.
4. After all lines validate, the application computes the exact `Decimal` total and checks the payment column's range. It inserts `customer_orders`, then each `order_items` row with `unit_price_at_order`. Each inventory decrement also requires `quantity_on_hand >= requested_quantity` and exactly one affected row.
5. A pending simulated payment with a server-generated reference and amount is inserted. The token is linked to the order. One `commit()` makes the token, header, lines, stock deductions, and payment durable together.
6. Only after commit does the application clear the cart/review and redirect to `/order-success`. The receipt/details loader checks customer ownership and computes totals from saved order prices.

Expected MySQL/validation exceptions explicitly roll back, keep the cart, and redirect to review with safe feedback. Closing an uncommitted InnoDB connection also discards its transaction, but unexpected application failures are not separately fault-injected by the suite. Connection/cursor cleanup occurs in `finally`. A connection failure during commit can leave the caller unsure whether commit succeeded; retrying the same token resolves the committed database outcome if the original request context remains available.

## Idempotency scope

The token is a 64-character random value issued for a checkout review. Its database primary key is the cross-connection/process serialization point. Cart/address/store/price-review changes invalidate the current session token. Retain token rows while orders exist; deleting them loses historical replay protection.

Two requests with the same valid review token and signed session can reuse one committed order and payment. A failure before commit rolls the token back too, allowing retry. After success, the updated session has no cart/token and a normal resubmission returns to review; a retry carrying the older valid cookie can still find the committed token. Distinct tokens are distinct checkout operations and can create separate orders. There is no general JSON idempotency-key API or payload hash.

## Other stock-changing workflows

| Operation | Serialization and atomic writes |
| --- | --- |
| Customer/manager cancellation | Lock parent customer order, require `PLACED`, check delivery, restore item quantities in ascending part order, cancel pending delivery, fail pending payments, set order `CANCELLED`, commit. Repeat attempts cannot restore again. Missing inventory rolls everything back. |
| Return request/review | Lock parent order before item/return records. Recheck purchased/previously accepted quantities. Approval adds stock to the original order's store and changes request status together. Rejection changes no stock. Stale forms and terminal status checks prevent repeat effects. |
| Supplier-order creation | Lock manager employee row, recheck role and latest creation version, validate store/supplier/part membership, insert header and saved supplier costs together. Creation does not change inventory. |
| Complete supplier receipt | Lock supplier order, require `PLACED`, lock/read lines in ascending part order, atomically upsert/add inventory, then set `RECEIVED`. Duplicate receipt and receive/cancel races serialize. Failure on a later line rolls back earlier additions. |
| Manager inventory edit | Lock the inventory row and compare displayed quantity/reorder level before setting absolute values. A stale edit cannot overwrite a changed count. This is value comparison, not a monotonic version counter; it does not detect an ABA change back to the same values. |
| Payment/delivery updates | Lock parent customer order before dependent state. Payment attempt/status and delivery expected-value checks reject stale actions. These are demonstration records; no external payment or delivery service is involved. |

Historical customer prices, supplier unit costs, and order shipping addresses are snapshots. Order details/receipts use those saved fields; catalog edits do not rewrite them. Product names/numbers remain live joins, so this is not an immutable snapshot of every receipt field. Cancellation retains headers/items for audit; the customer history filters cancelled orders while manager history includes them.

## Locking, isolation, and remaining gaps

- All application tables are InnoDB. Connections inherit the MySQL server's transaction isolation and SQL mode; the app does not set them. The Docker/CI environment uses MySQL 8.4 defaults, including `REPEATABLE-READ` and strict SQL mode. The stock decisions use locking current reads, not earlier non-locking snapshots. Other isolation modes have not been validated by this workflow.
- Checkout's joined locking read can lock matching `parts` records as well as inventory. Shared products can therefore contend across stores, and product edits can wait on checkout. Ascending inventory access reduces one source of deadlocks; it does not eliminate all deadlocks across joined queries, foreign keys, and other workflows.
- Parent-order locks serialize operations on the same order. Inventory increments/decrements acquire row locks too, so independent orders cannot lose stock updates. Direct SQL/import tools must follow the same application invariants; not every cross-table business rule is a database constraint.
- Locks are released at commit/rollback. There is no automatic deadlock/lock-timeout retry, distributed retry protocol, or connection pool. A failed transaction returns a controlled error/review path for a user retry. No sustained-contention, throughput, latency, or high-availability claim is made.
- Manager roles are re-read by authorization decorators on each request. Personnel changes and supplier creation also recheck under transaction locks, but most manager operations do not linearize role revocation with an already-authorized request. Global manager access to all stores is intentional.
- Tests launch concurrent Flask requests on separate connections, synchronized at request start. They verify specific resulting invariants, not every possible scheduler interleaving, multi-process behavior, network partition, or crash/durability outcome. There is no dedicated checkout-versus-supplier-receipt or checkout-versus-live-inventory-edit race test; existing tests cover stale stock review and concurrent supplier additions separately.

See [testing evidence](testing.md) for the real-database cases supporting these statements.
