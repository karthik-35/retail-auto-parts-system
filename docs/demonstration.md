# Phase III demonstration and submission checklist

Use a separate synthetic database for demonstrations that create or modify records. The isolated test runner creates one and prints its name. Do not alter the development `.env` or reuse real customer details in screenshots. If starting a separate demo server, override `MYSQL_DATABASE` only in that terminal process and use a different local port; confirm the generated test-schema name first.

## Suggested PPT outline

| Slide | Content and evidence |
| --- | --- |
| 1 | Project purpose, confirmed team members and presentation roles |
| 2 | Customer/store requirements, two stores and expansion, simulated-payment scope |
| 3 | Original ER/schema diagrams plus the checkout-token addition and important constraints |
| 4 | Customer registration/profile, branch choice, catalog and cart screenshots |
| 5 | Checkout transaction, price snapshot, duplicate-token behavior and cancellation audit |
| 6 | Manager operations: inventory, supplier receipt, returns and demo payment history |
| 7 | Employee roles/deactivation, adding stores, reports and delivery tracking |
| 8 | Test results, concurrency/rollback examples, data-preservation evidence and limitations |
| 9 | Verified team contributions, lessons learned and short demonstration plan |

Create the final PPT and rehearse screen sharing using the instructor’s Zoom/Canvas directions. This outline is source material, not a completed slide deck or a submitted presentation.

## Demonstration sequence

1. Start the isolated demo and show the home/navigation and both store locations.
2. Register a synthetic customer, sign in, and save contact details/default shipping address.
3. Choose the second store, search/filter a part, add it, adjust quantity, and place an order with a simulated payment. Show the saved order lines and exact stock deduction at that store.
4. Cancel this placed test order. Refresh My Orders to show it remains hidden; show its retained admin/database record and restored stock. A repeated cancellation must not restore stock again.
5. Create another order. As manager, plan its delivery date/tracking, review its pending demo payment, and advance through processing/shipped. As customer, show delivery and payment history.
6. Request a partial item return; as manager approve it after simulated inspection. Show original-store stock restored once and a repeat decision rejected. Explain that no refund is automatic.
7. Create a supplier purchase order at explicit supplier unit costs. Receive the entire order and show correct-store inventory increased once. Demonstrate that received orders cannot be received/cancelled again.
8. Add a synthetic employee, sign in as Staff, and show the assigned-store workspace and denied admin access. Deactivate that account as another manager and demonstrate its access is revoked while history remains.
9. Add a test store, show it in the inventory/purchasing/customer selectors, and explain that it has no stock until stocked. Generate daily, weekly and monthly reports and explain current-state versus period values.
10. Show the test commands/results, transaction failure recovery, and the completed requirements checklist.

## Manual browser checks still to perform

- Keyboard-only navigation, visible focus, meaningful labels, screen-reader output and horizontally scrollable tables.
- A human pass on a real phone and the browsers used for the presentation, including Safari/Firefox if applicable.
- Cancel a confirmation dialog to confirm no action occurs, then approve the intended action.
- Browser Back/Forward after cancellation/logout, refresh of successful POST redirects, and expired/stale forms.
- Slow network/temporarily unavailable MySQL behavior, recovery instructions, and usability of long tables.
- Full presentation rehearsal with the actual PPT, screen sharing, credentials entered privately, and agreed speaking roles.

Automated headless Chrome already checked key forms/dialogs/JavaScript and page overflow at 1365/390/320 pixels. The Python suites verify authorization, CSRF, stale/duplicate submissions, transactions, and inventory; neither substitutes for this final human pass.

## Submission package

- Confirm which earlier Phase I and Phase II reports were submitted; attach those complete documents and their diagrams/screenshots.
- Review the Phase III report and manual, add each member’s verified contributions, and include sanitized screenshots from synthetic data.
- Create/rehearse the PPT, retaining the explicit simulated-payment and preserved-history explanations.
- Run both test commands and retain their summaries with the final commit ID.
- Review `git status`, then create a source archive of the committed tree, for example `git archive --format=zip --output=/tmp/retail-auto-parts-phase-iii-source.zip HEAD`.
- Inspect the archive filenames for excluded content. Do not include `.env`, passwords, `.venv`, caches, generated test logs or development database exports.
- Each team member submits through Canvas as the handout requires. No automated Canvas or Zoom submission has been performed.
