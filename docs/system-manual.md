# Retail Auto Parts System manual

This manual covers the customer, employee, and manager workflows of the local university project. Start at **http://127.0.0.1:5001** after following the [README setup instructions](../README.md). The system uses the existing MySQL database; do not import fresh-install SQL over an existing database.

## Start and sign in

Activate `.venv` and run `python app.py`. Debugging is off by default. If an older server is running on port 5001, stop that project process before starting the updated copy. Configuration comes from `.env`; never include it in a submission or screenshot.

Choose **Sign in** and the appropriate account type. Customers can use **Create an account**. Employee accounts are created by a manager. Initial manager setup and recovery use the local `create-account` and `set-password` commands documented in the README; passwords are entered at hidden prompts. Placeholder Phase II password hashes cannot authenticate and are not replaced automatically.

| Account | Access |
| --- | --- |
| Signed-in customer | Own profile, cart/orders, returns, payment history and delivery details |
| Staff | Read-only inventory and recent orders for the database-assigned store |
| Manager/Admin | Administration across stores, including personnel, products, orders, stock, reports and deliveries |
| Inactive employee | No employee login or access through an old employee session |

For a classroom demonstration, `DEMO_MODE=true` permits shared anonymous shopping as customer 1. Account pages, return requests, payment history, and delivery tracking require actual customer login. Set `DEMO_MODE=false` to require sign-in for all customer transactions. Sign-in/sign-out clears prior session/cart data; choose your shopping store after signing in.

## Customer workflow

1. **Create an account.** Enter name, email, optional phone, default delivery address, a unique username, and a password of at least 12 characters. Confirm the password, then sign in. Duplicate email/usernames produce feedback and do not overwrite another account.
2. **My Account.** Update your contact details and default shipping address. Changes apply to your account only and do not rewrite previous orders or change your password.
3. **Change store.** Choose a location. Confirming a different store clears the cart because available stock belongs to a specific location. Cancelling the dialog keeps the current store/cart.
4. **Shop.** Search by name or part number; sort by name/price and filter new/rebuilt/in-stock items. Each card shows the price, description, condition, and selected-store availability. Add in-stock products to the cart.
5. **Cart.** Increase/decrease quantities or remove a product. The demonstration allows 1–10 units per product. If stock changed, reduce unavailable quantities before checkout.
6. **Checkout.** Review or save the full shipping address, review current prices/quantities, choose Simulated card or Cash (demo), and place the order. No card details or money are collected. If prices or stock changed, the operation rolls back and asks for a fresh review. Repeated submissions cannot create duplicate orders or payments.
7. **My Orders.** Open an order for purchased items/prices, totals, and shipping address. Placed orders have a **Cancel Order** button and a confirmation dialog. Cancellation restores stock once and removes the order from this list after redirect and refresh. Its database record and payment history remain for auditing. Processing/shipped/delivered orders cannot be cancelled.
8. **Delivery progress.** Open the link in order details to see expected, shipped, and delivered dates, tracking number, and latest demo payment status. An unscheduled order may have no delivery record yet.
9. **Returns.** From a shipped/delivered order, choose **Manage item returns**. Select a purchased item, eligible quantity, and reason. One pending request per item is allowed; previously accepted quantities consume its allowance. **My Returns** shows decisions. Approval is a manager action after verifying restock eligibility; no refund is automatic.
10. **My Payments.** Review your pending, successful, failed, and demo-refunded records, including attempts associated with cancelled orders. Only managers update the demonstration ledger.

## Staff workflow

Choose **Employee (staff or manager)** at sign-in. Staff land in **Store mode**, showing current inventory/reorder thresholds and the 50 most recent orders for their assigned location. Changing a URL parameter cannot switch the assigned store. Managers handle administration and write operations. Employees must use a customer account to shop.

## Manager workflow

The **Admin** navigation links to these sections:

| Section | Operation |
| --- | --- |
| Overview | Review products, stock, low-stock records, order statuses, and non-cancelled order value |
| Orders | Inspect all orders, including cancellations; open items and apply valid status changes |
| Products | Add/edit supplier, part number, name, description, condition and price; historical purchased prices remain unchanged |
| Inventory | Add a store/part row or edit stock/reorder levels; a changed displayed value requires reload before saving |
| Customers & suppliers | Review existing customer and supplier contacts |
| Supplier orders | Select supplier/store and parts; enter quantities and agreed unit costs; review and receive/cancel placed purchase orders |
| Returns | Inspect the order/item/reason, approve eligible restock or reject; final decisions cannot be applied twice |
| Payments | Inspect attempts, change permitted statuses, and intentionally create a new pending attempt after failure |
| Employees | Create logins, edit assignments/roles/contact details, explicitly reset passwords, deactivate/reactivate employees |
| Stores | Add locations or edit contact information; stock the new location through Inventory or Supplier orders |
| Reports | Generate daily, weekly, and monthly parts/personnel reports for selected stores |
| Deliveries | Review order/payment/delivery information, plan expected dates and assign tracking numbers |

### Fulfillment and deliveries

Open **Orders → order details**. Allowed transitions are `PLACED → PROCESSING → SHIPPED → DELIVERED`. A placed order can instead be cancelled. Status changes require confirmation. Cancelled/delivered orders are terminal.

Use **Manage delivery** to set the expected date/tracking number before shipment or while shipped. Saving this form does not ship the order. Use the order status controls when actual shipment/completion occurs; those actions record the database’s current date. The expected date cannot precede the order date or an existing shipment date. Tracking numbers must be unique. Stale forms must be reloaded. Cancelled/delivered records are read-only.

The delivery list includes cancellations and the most recent payment attempt. Use its linked **Payment history** to see all attempts. Do not infer that a pending demo payment means real money was collected.

### Replenishment and returns

Supplier ordering requires selecting a receiving store and loading the selected supplier’s parts. Check desired lines, then enter quantity and supplier unit cost. Only checked lines are required. Creation records the signed-in manager and saved costs; no inventory changes yet.

Choose **Receive complete delivery** only after all lines have arrived. Receipt adds every quantity to the purchase order’s store once, preserving reorder levels and creating missing inventory rows. Partial receipts are not modeled. **Cancel** stops a placed purchase order without changing stock. A received/cancelled purchase order cannot be reopened or received again.

For a customer return, approve only after the returned units are suitable for restocking. Approval restores the quantity to the original customer order’s store once. Rejection restores nothing. A missing stock row or database failure rolls back the entire decision. The order and payment statuses remain unchanged by return review.

### Employee and store administration

An employee must have a valid store, unique username/email, and role. A new password is required for creation. On editing, leave both password fields blank to retain the old password. Staff see assigned-store information; managers/admins can manage all locations. Deactivation removes access while retaining employee references on historical purchase orders. Reactivation uses the edit screen.

Managers cannot deactivate/demote themselves or remove the last manager. If an employee’s role or assigned store changed after loading the form, reload before saving. New stores appear automatically in all store selectors; create inventory or receive stock before customers can buy there. Stores and historical records are never deleted through these screens.

### Reading reports correctly

Choose Daily, Weekly, or Monthly, a date within the desired period, and a store or All stores. Weeks run Monday–Sunday; months use calendar boundaries. Activity is selected by order placement date in database local time.

Order values use saved purchase prices. Cancelled orders have a separate audit row; parts ordered units/value exclude them. These are gross order amounts, not net revenue or payment totals, and do not subtract returns. Stock/reorder status and employee roles/assignments show current state. Employee purchasing counts cover all receiving stores for that employee, with the selected-store filter applied to the employee’s current assignment.

## Errors and recovery

| Feedback | Recovery |
| --- | --- |
| Invalid/expired form or CSRF | Reload the page, review current values, and submit its fresh form |
| Stock or price changed | Return to cart/checkout and review the updated quantity/price |
| Duplicate email, username, part number, or tracking number | Choose a unique value; the original record remains intact |
| Form already used or record changed | Reload before an intentional new action; do not retry old form data |
| Database temporarily unavailable | Check local MySQL availability and environment configuration, then reload; users receive no raw exception/credentials |
| Login rejected for a Phase II demo user | Use the authorized local password setup command; do not replace `.env` or reset the database |

Never solve an application error by dropping, truncating, or reseeding the development database. Run transactional checks through the isolated test runner. See [demonstration and manual checks](demonstration.md) before presenting.
