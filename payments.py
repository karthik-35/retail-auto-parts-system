"""Demo payment records only: no processor, money movement, or card data."""
from decimal import Decimal
from uuid import uuid4

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from auth import admin_required, customer_login_required
from db import database
from orders import load_order

payments = Blueprint('payments', __name__)
METHODS = {'SIMULATED_CARD': 'Simulated card', 'CASH': 'Cash (demo)'}
TRANSITIONS = {'PENDING': ('SUCCESS', 'FAILED'), 'SUCCESS': ('REFUNDED',), 'FAILED': (), 'REFUNDED': ()}
MAX_AMOUNT = Decimal('99999999.99')


def valid_method(method):
    if method not in METHODS:
        raise ValueError('Choose a supported demo payment method.')
    return method


def valid_amount(amount):
    if (not amount.is_finite() or not Decimal('0') <= amount <= MAX_AMOUNT
            or amount != amount.quantize(Decimal('0.01'))):
        raise ValueError('The order total cannot be recorded as one payment (maximum $99,999,999.99).')
    return amount.quantize(Decimal('0.01'))


def insert_pending_payment(cursor, order_id, method, amount):
    """Caller owns the new order or holds its lock and has checked for duplicate attempts."""
    valid_method(method)
    amount = valid_amount(amount)
    reference = 'DEMO-' + uuid4().hex
    cursor.execute('''
        INSERT INTO payments (order_id, payment_method, amount, payment_status, transaction_reference)
        VALUES (%s, %s, %s, 'PENDING', %s)
    ''', (order_id, method, amount, reference))


def locked_order_total(cursor, order_id):
    cursor.execute('SELECT quantity, unit_price_at_order FROM order_items WHERE order_id = %s ORDER BY part_id FOR UPDATE',
                   (order_id,))
    items = cursor.fetchall()
    if not items:
        raise ValueError('An order without purchased items cannot have a payment recorded.')
    return valid_amount(sum((item['quantity'] * item['unit_price_at_order'] for item in items), Decimal('0.00')))


def locked_payments(cursor, order_id):
    cursor.execute('''
        SELECT payment_id, order_id, payment_status, amount FROM payments
        WHERE order_id = %s ORDER BY payment_id FOR UPDATE
    ''', (order_id,))
    return cursor.fetchall()


def create_attempt(order_id, method, version):
    valid_method(method)
    if (not isinstance(version, str) or not version.isascii() or not version.isdecimal()
            or len(version) > 10 or int(version) > 2147483647):
        raise ValueError('Reload the payment page before creating a payment attempt.')
    with database(transaction=True) as (_, cursor):
        cursor.execute('SELECT order_id, order_status FROM customer_orders WHERE order_id = %s FOR UPDATE', (order_id,))
        order = cursor.fetchone()
        if order is None:
            abort(404)
        if order['order_status'] == 'CANCELLED':
            raise ValueError('A cancelled order cannot receive a new payment attempt.')
        records = locked_payments(cursor, order_id)
        latest = max((row['payment_id'] for row in records), default=0)
        if int(version) != latest:
            raise ValueError('Payment history changed. Review the latest attempts before trying again.')
        if any(row['payment_status'] != 'FAILED' for row in records):
            raise ValueError('This order already has a pending, successful, or refunded payment. Review its existing record.')
        total = locked_order_total(cursor, order_id)
        insert_pending_payment(cursor, order_id, method, total)


def change_status(payment_id, target, expected):
    if target not in {'SUCCESS', 'FAILED', 'REFUNDED'} or expected not in TRANSITIONS:
        raise ValueError('Choose a valid payment status change.')
    with database(transaction=True) as (_, cursor):
        # Locate the parent first, then lock it before its payment rows, as checkout/cancellation do.
        cursor.execute('SELECT order_id FROM payments WHERE payment_id = %s', (payment_id,))
        parent = cursor.fetchone()
        if parent is None:
            abort(404)
        cursor.execute('SELECT order_id, order_status FROM customer_orders WHERE order_id = %s FOR UPDATE',
                       (parent['order_id'],))
        order = cursor.fetchone()
        if order is None:
            abort(404)
        records = locked_payments(cursor, order['order_id'])
        record = next((row for row in records if row['payment_id'] == payment_id), None)
        if record is None:
            abort(404)
        if record['payment_status'] != expected or target not in TRANSITIONS[record['payment_status']]:
            raise ValueError('That payment status change is no longer available. Refresh the page; no changes were made.')
        if target == 'SUCCESS':
            if order['order_status'] == 'CANCELLED':
                raise ValueError('A cancelled order cannot be marked as successfully paid.')
            if any(row['payment_id'] != payment_id and row['payment_status'] in {'SUCCESS', 'REFUNDED'} for row in records):
                raise ValueError('This order already has a successful or refunded payment. Duplicate success is not allowed.')
            total = locked_order_total(cursor, order['order_id'])
            if record['amount'] != total:
                raise ValueError('This payment does not match the saved order total. Mark the pending attempt failed and review the order.')
        cursor.execute('''
            UPDATE payments SET payment_status = %s
            WHERE payment_id = %s AND payment_status = %s
        ''', (target, payment_id, expected))
        if cursor.rowcount != 1:
            raise ValueError('The payment changed during review. No changes were saved.')


def order_payment_data(order_id, manager=False):
    order, items, total = load_order(order_id, admin=manager)
    with database() as (_, cursor):
        cursor.execute('''
            SELECT payment_id, order_id, payment_date, payment_method, amount, payment_status, transaction_reference
            FROM payments WHERE order_id = %s ORDER BY payment_id DESC
        ''', (order_id,))
        records = cursor.fetchall()
    return {
        'order': order, 'records': records, 'total': total, 'methods': METHODS,
        'transitions': TRANSITIONS, 'manager': manager,
        'successful': sum((row['amount'] for row in records if row['payment_status'] == 'SUCCESS'), Decimal('0.00')),
        'refunded': sum((row['amount'] for row in records if row['payment_status'] == 'REFUNDED'), Decimal('0.00')),
        'payment_version': max((row['payment_id'] for row in records), default=0),
        'can_create': bool(items) and total <= MAX_AMOUNT and order['order_status'] != 'CANCELLED'
                      and all(row['payment_status'] == 'FAILED' for row in records),
    }


@payments.route('/payments')
@customer_login_required
def history():
    with database() as (_, cursor):
        cursor.execute('''
            SELECT p.payment_id, p.order_id, p.payment_date, p.payment_method,
                   p.amount, p.payment_status, p.transaction_reference, co.order_status
            FROM payments p JOIN customer_orders co ON co.order_id = p.order_id
            WHERE co.customer_id = %s ORDER BY p.payment_date DESC, p.payment_id DESC
        ''', (session['customer_id'],))
        records = cursor.fetchall()
    return render_template('payments.html', records=records, methods=METHODS)


@payments.route('/orders/<int:order_id>/payments')
@customer_login_required
def order_history(order_id):
    return render_template('order_payments.html', **order_payment_data(order_id))


@payments.route('/admin/payments')
@admin_required
def admin_history():
    status = request.args.get('status', '')
    if status not in TRANSITIONS:
        status = ''
    with database() as (_, cursor):
        cursor.execute('''
            SELECT p.payment_id, p.order_id, p.payment_date, p.payment_method, p.amount,
                   p.payment_status, p.transaction_reference, co.order_status, c.full_name
            FROM payments p JOIN customer_orders co ON co.order_id = p.order_id
            JOIN customers c ON c.customer_id = co.customer_id
            WHERE (%s = '' OR p.payment_status = %s)
            ORDER BY p.payment_date DESC, p.payment_id DESC
        ''', (status, status))
        records = cursor.fetchall()
    return render_template('admin/payments.html', records=records, methods=METHODS, status=status, statuses=TRANSITIONS)


@payments.route('/admin/orders/<int:order_id>/payments')
@admin_required
def admin_order(order_id):
    return render_template('admin/order_payments.html', **order_payment_data(order_id, manager=True))


@payments.route('/admin/orders/<int:order_id>/payments/create', methods=['POST'])
@admin_required
def create(order_id):
    try:
        create_attempt(order_id, request.form.get('payment_method', ''), request.form.get('payment_version', ''))
        flash('Pending demo payment created. No money was collected.', 'success')
    except ValueError as error:
        flash(str(error), 'warning')
    return redirect(url_for('payments.admin_order', order_id=order_id))


@payments.route('/admin/payments/<int:payment_id>/status', methods=['POST'])
@admin_required
def update_status(payment_id):
    try:
        change_status(payment_id, request.form.get('payment_status', ''), request.form.get('expected_status', ''))
        flash('Demo payment status updated. No money was moved.', 'success')
    except ValueError as error:
        flash(str(error), 'warning')
    return redirect(url_for('payments.admin_history'))
