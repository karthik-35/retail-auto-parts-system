# Phase III requirements review

Reviewed November 6, 2026 against the six-page **CSCE 4350.001 Fall 2026 project handout**, supplied as `Project (3)(1).pdf`. Local Phase I proposal copies and both Phase II report copies were also checked for functional commitments. They describe simulated payments and the same customer/store workflows below. The team must confirm the final versions for submission.

The handout distinguishes minimum operations from example menus. Department, owned-car details, raw card numbers, a particular frontend framework, and AJAX are examples rather than mandatory schema additions. The implementation follows the existing MySQL schema and the team’s Flask/Bootstrap design.

## Application requirements

| Requirement and handout page | Before this review | Current result and evidence |
| --- | --- | --- |
| Relational database application, p. 1 | Complete | Flask with MySQL/InnoDB, real joins, parameterized SQL, foreign keys, checks, and explicit transactions |
| Two stores and expansion, p. 2 | Partial: store-aware tables/admin stock, shopping fixed to one store | Complete: customer store selection, store creation/editing, correct-store checkout and restoration; two synthetic stores in fresh installs |
| Customer mode and store mode, pp. 2–3 | Partial: customers/managers, staff unable to sign in | Complete: customer workspace, authenticated staff workspace for assigned store, manager administration |
| Customer registration/login and stored contact information, p. 2 and Phase I | Partial: local account CLI, no web signup/profile | Complete: `/register`, `/account`, hashed passwords, customer-owned contact details and reusable default address |
| Web ordering, browsing/search, selected-part price/stock/condition, p. 2 | Complete | Catalog cards show details; search, condition/stock filters, sorting, cart, reviewed checkout |
| Credit-card payment, p. 2 | Simulated, consistent with Phase I/II | Complete within agreed demo scope: simulated-card/cash ledger, customer history, manager status review; no real money/card data |
| Customer activity history, p. 2 | Complete | Customer-owned orders/items, returns, payments; delivery progress added. Cancelled orders stay in the database/admin audit and are intentionally hidden from My Orders |
| Add/change/delete employees and employee login, p. 3 | Missing web administration | Complete with preserved history: create/edit employees, explicit password reset, deactivate/reactivate, assignment/role controls. “Delete” means remove active access, not physical deletion of referenced employees |
| Order/reorder/stop orders and returns, p. 3 | Complete | Supplier purchase orders can replenish existing or new stock; complete receipt once; cancel placed supplier orders. Customer order cancellation and reviewed item returns restore stock once |
| Update personnel and parts information, p. 3 | Partial: parts complete, personnel missing | Complete: employee/store administration plus existing product add/edit and inventory controls |
| Reports on parts and employee status, pp. 3–4 | Missing dated reports | Complete: daily, Monday–Sunday weekly, calendar-month reports, selected-store/all-store views, current stock/reorder status, order values, employee roles and purchasing activity |
| Delivery management with order/delivery dates, payment method, cancellations, p. 3 | Partial: delivery statuses updated through orders, no management screen | Complete: manager delivery list/details, expected date/tracking edits, actual shipment/completion dates through order controls, cancellation audit, latest payment method/status, customer-owned tracking |
| Menu-driven GUI, pp. 3–4 | Complete | Responsive Bootstrap navigation, forms, tables, dialogs, status feedback; new screens use the shared layout |
| Testing and integrity, pp. 4–6 | Existing unit/MySQL coverage | Expanded to 133 unit + 74 isolated MySQL tests; additional headless Chrome checks; all pass |

No new migration or application dependency was needed for this review. The previously implemented `checkout_requests` migration remains the only addition to the Phase II schema.

## Report and demonstration deliverables

| Required deliverable, pp. 1–2 | Status | Submission action |
| --- | --- | --- |
| Comprehensive Phase III report | Partially assembled | Use [Phase III implementation report](phase-iii-report.md); append the team’s confirmed complete Phase I and II reports, including original diagrams/screenshots |
| Changes from Phase II and problems/solutions | Complete source text | Included in the implementation report; review as a team |
| System manual | Complete | [System manual](system-manual.md) and [setup README](../README.md) |
| All program sources | Complete in Git | Submit a clean archive of the reviewed commit; exclude local credentials, environments, generated files, and development data |
| Actual individual contributions | Needs team confirmation | Earlier reports describe prior work/plans, not evidence of Phase III work; enter verified responsibilities and supporting commits/tests |
| PPT presentation via Zoom | Team action remains | [Demonstration checklist and slide outline](demonstration.md); build/rehearse the final PPT with each presenter’s verified contribution |
| Canvas submission by every team member | Team action remains | Each member uploads required materials and follows the instructor’s current Canvas directions |

The handout lists Phase III due November 20, 2026. Canvas schedule changes were not checked. No Canvas submission or external presentation upload was performed.

## Verification and limitations

- Unit suite: `python -m unittest discover -s tests -v` — 207 discovered, 133 passed, 74 MySQL tests intentionally skipped.
- Isolated MySQL: `python scripts/run_mysql_tests.py` — all 74 passed. The final regression run used `retail_auto_parts_test_656a99ceb102`; generated schemas are retained, never dropped.
- Regression coverage includes authentication, every POST’s CSRF check, role revocation, customer ownership, duplicate/concurrent requests, price changes, rollback, stock restoration, report boundaries, and delivery/cancellation races.
- Headless Chrome used an isolated test schema and fresh browser contexts: registration/login, store-change confirmation, cart, saved address, checkout JavaScript, manager delivery planning, fulfillment confirmation, and customer tracking passed. Sixteen pages passed navigation/overflow checks at 1365, 390, and 320 pixels (48 page/width checks), with no JavaScript errors. Account, report, and delivery screenshots were visually reviewed at desktop and mobile widths.
- Ten read-only HTTP checks passed against the restarted development server at `127.0.0.1:5001`, including catalog/search and protected admin redirects.
- Row fingerprints for all 14 development tables matched before/after this work, including credentials. No real orders, profiles, inventory, employees, stores, or payments were changed.
- Headless checks are automated browser verification, not a full human usability/accessibility review. Manual keyboard/screen-reader navigation, browser back/forward behavior, Safari/Firefox, real-device layouts, and the team’s demonstration rehearsal remain.

Real payment processing, automatic refunds, partial supplier receipts, email delivery, historical stock/personnel snapshots, and public deployment remain outside the agreed course-demo scope. Existing schema and data for related concepts were preserved.
