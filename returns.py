"""Customer returns using the existing table; approval also commits stock restoration."""
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from auth import customer_login_required
from db import database
from orders import load_order

returns = Blueprint('returns', __name__)
ELIGIBLE_ORDER_STATUSES = {'SHIPPED', 'DELIVERED'}
RETURN_STATUSES = ('REQUESTED', 'APPROVED', 'REJECTED', 'COMPLETED')


def whole_number(value, minimum=1):
    if (not isinstance(value, str) or not value.isascii() or not value.isdecimal()
            or len(value) > 10 or not minimum <= int(value) <= 2147483647):
        raise ValueError('Enter a valid whole-number quantity or reload the return form.')
    return int(value)


def return_balance(purchased, records):
    """Rejected requests release eligibility; historical completed returns still count."""
    reserved = sum(row['quantity'] for row in records if row['return_status'] != 'REJECTED')
    return {
        'available': max(0, purchased - reserved),
        'pending': any(row['return_status'] == 'REQUESTED' for row in records),
        'version': max((row['return_id'] for row in records), default=0),
    }


def submit_return(order_id, part_id, quantity, reason, version, customer_id):
    with database(transaction=True) as (_, cursor):
        # All requests and decisions lock the order first, just like order cancellation.
        cursor.execute('''
            SELECT order_id, store_id, order_status FROM customer_orders
            WHERE order_id = %s AND customer_id = %s FOR UPDATE
        ''', (order_id, customer_id))
        order = cursor.fetchone()
        if order is None:
            abort(404)
        if order['order_status'] not in ELIGIBLE_ORDER_STATUSES:
            raise ValueError('Returns are available only after an order has shipped.')
        cursor.execute('SELECT quantity FROM order_items WHERE order_id = %s AND part_id = %s FOR UPDATE',
                       (order_id, part_id))
        item = cursor.fetchone()
        if item is None:
            abort(404)
        cursor.execute('''
            SELECT return_id, quantity, return_status FROM customer_returns
            WHERE order_id = %s AND part_id = %s ORDER BY return_id FOR UPDATE
        ''', (order_id, part_id))
        balance = return_balance(item['quantity'], cursor.fetchall())
        # The form records the last request ID. Replaying it stays stale even after review.
        if version != balance['version']:
            raise ValueError('Return requests changed since this form loaded. Review the latest requests before submitting again.')
        if balance['pending']:
            raise ValueError('This item already has a return request awaiting review.')
        if not 1 <= quantity <= balance['available']:
            raise ValueError('The return quantity exceeds the quantity still eligible for return.')
        cursor.execute('''
            INSERT INTO customer_returns (order_id, part_id, quantity, reason, return_status)
            VALUES (%s, %s, %s, %s, 'REQUESTED')
        ''', (order_id, part_id, quantity, reason))


def review_return(return_id, target):
    if target not in {'APPROVED', 'REJECTED'}:
        raise ValueError('Choose approve or reject.')
    with database(transaction=True) as (_, cursor):
        # Discover the parent without taking a return lock ahead of the order lock.
        cursor.execute('SELECT order_id FROM customer_returns WHERE return_id = %s', (return_id,))
        parent = cursor.fetchone()
        if parent is None:
            abort(404)
        cursor.execute('SELECT order_id, store_id, order_status FROM customer_orders WHERE order_id = %s FOR UPDATE',
                       (parent['order_id'],))
        order = cursor.fetchone()
        if order is None:
            abort(404)
        cursor.execute('''
            SELECT return_id, part_id, quantity, return_status FROM customer_returns
            WHERE return_id = %s AND order_id = %s FOR UPDATE
        ''', (return_id, order['order_id']))
        record = cursor.fetchone()
        if record is None:
            abort(404)
        if record['return_status'] != 'REQUESTED':
            raise ValueError('This return has already been reviewed. No changes were made.')
        if target == 'APPROVED':
            if order['order_status'] not in ELIGIBLE_ORDER_STATUSES:
                raise ValueError('This order is not eligible for return approval. Review or reject the request.')
            cursor.execute('SELECT quantity FROM order_items WHERE order_id = %s AND part_id = %s FOR UPDATE',
                           (order['order_id'], record['part_id']))
            item = cursor.fetchone()
            cursor.execute('''
                SELECT quantity, return_status FROM customer_returns
                WHERE order_id = %s AND part_id = %s ORDER BY return_id FOR UPDATE
            ''', (order['order_id'], record['part_id']))
            restored = sum(row['quantity'] for row in cursor.fetchall()
                           if row['return_status'] in {'APPROVED', 'COMPLETED'})
            # Recheck totals at approval, including legacy requests created outside this UI.
            if item is None or record['quantity'] <= 0 or restored + record['quantity'] > item['quantity']:
                raise ValueError('Approving this request would exceed the purchased quantity. Review or reject the request.')
            cursor.execute('''
                UPDATE inventory SET quantity_on_hand = quantity_on_hand + %s
                WHERE store_id = %s AND part_id = %s
            ''', (record['quantity'], order['store_id'], record['part_id']))
            if cursor.rowcount != 1:
                raise ValueError('Inventory is missing for this product at the original store. No changes were saved.')
        cursor.execute('''
            UPDATE customer_returns SET return_status = %s
            WHERE return_id = %s AND return_status = 'REQUESTED'
        ''', (target, return_id))
        if cursor.rowcount != 1:
            raise ValueError('This return changed during review. No changes were saved.')


@returns.route('/returns')
@customer_login_required
def history():
    with database() as (_, cursor):
        cursor.execute('''
            SELECT cr.return_id, cr.order_id, cr.part_id, cr.return_date, cr.quantity,
                   cr.reason, cr.return_status, p.part_name, p.part_number
            FROM customer_returns cr JOIN customer_orders co ON co.order_id = cr.order_id
            JOIN parts p ON p.part_id = cr.part_id
            WHERE co.customer_id = %s ORDER BY cr.return_date DESC, cr.return_id DESC
        ''', (session['customer_id'],))
        records = cursor.fetchall()
    return render_template('returns.html', returns=records)


@returns.route('/orders/<int:order_id>/returns')
@customer_login_required
def order_returns(order_id):
    order, items, _ = load_order(order_id)
    with database() as (_, cursor):
        cursor.execute('''
            SELECT cr.return_id, cr.order_id, cr.part_id, cr.return_date, cr.quantity,
                   cr.reason, cr.return_status, p.part_name, p.part_number
            FROM customer_returns cr JOIN parts p ON p.part_id = cr.part_id
            WHERE cr.order_id = %s ORDER BY cr.return_id DESC
        ''', (order_id,))
        records = cursor.fetchall()
    for item in items:
        item.update(return_balance(item['quantity'], [row for row in records if row['part_id'] == item['part_id']]))
    return render_template('order_returns.html', order=order, items=items, returns=records,
                           eligible=order['order_status'] in ELIGIBLE_ORDER_STATUSES)


@returns.route('/orders/<int:order_id>/items/<int:part_id>/returns', methods=['POST'])
@customer_login_required
def request_return(order_id, part_id):
    try:
        quantity = whole_number(request.form.get('quantity'))
        version = whole_number(request.form.get('return_version'), minimum=0)
        reason = request.form.get('reason', '').strip()
        if not 1 <= len(reason) <= 255:
            raise ValueError('Enter a reason for your return (1–255 characters).')
        submit_return(order_id, part_id, quantity, reason, version, session['customer_id'])
        flash('Return requested. You can track the manager’s decision here.', 'success')
    except ValueError as error:
        flash(str(error), 'warning')
    return redirect(url_for('returns.order_returns', order_id=order_id))
