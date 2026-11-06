# Database scripts

`schema.sql` is a schema-only snapshot of the existing database, with its real foreign keys, checks, and enum values. It contains no data or credentials. Import it **only into a new, empty schema**; do not run it over the development database.

`001_checkout_requests.sql` is the only application migration. It adds an InnoDB table that associates a unique checkout token with a customer and order. The token and order are committed in the same transaction. Concurrent submissions of the same checkout wait on the token's primary key and reuse the committed order; they cannot deduct inventory twice. No existing columns or rows are changed. Keep these tokens for as long as their orders exist so old signed checkout requests remain idempotent.

The migration was applied to the local development database during implementation. Other installations must apply it before placing orders. The migration is safe to rerun when the table already has this definition; it does not upgrade an incompatible pre-existing table.
