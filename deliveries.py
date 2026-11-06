"""Delivery scheduling and tracking; fulfillment status stays in the order workflow."""
from datetime import date

import mysql.connector
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from auth import admin_required, customer_login_required
from db import database
from orders import VALID_TRANSITIONS

deliveries = Blueprint('deliveries', __name__)
DELIVERY_SELECT = '''
    SELECT co.order_id,co.customer_id,co.store_id,co.order_date,co.order_status,co.shipping_address,
           c.full_name,s.store_name,d.delivery_id,d.delivery_status,d.shipped_date,
           d.expected_delivery_date,d.delivered_date,d.tracking_number,p.payment_method,p.payment_status
    FROM customer_orders co JOIN customers c ON c.customer_id=co.customer_id
    JOIN stores s ON s.store_id=co.store_id LEFT JOIN deliveries d ON d.order_id=co.order_id
    LEFT JOIN payments p ON p.payment_id=(SELECT MAX(p2.payment_id) FROM payments p2 WHERE p2.order_id=co.order_id)
'''


def load_delivery(order_id, customer=None):
    with database() as (_, cursor):
        query = DELIVERY_SELECT + ' WHERE co.order_id=%s'
        params = (order_id,)
        if customer is not None:
            query += ' AND co.customer_id=%s'
            params += (customer,)
        cursor.execute(query, params)
        order = cursor.fetchone()
        if order is None:
            abort(404)
    return order


def delivery_fields(form):
    raw_date = form.get('expected_delivery_date', '').strip()
    expected = None
    if raw_date:
        try:
            expected = date.fromisoformat(raw_date)
            if raw_date != expected.isoformat() or expected.year < 1000:
                raise ValueError
        except ValueError:
            raise ValueError('Enter a valid expected delivery date (YYYY-MM-DD).') from None
    tracking = form.get('tracking_number', '').strip()
    if len(tracking) > 100 or any(ord(char) < 32 for char in tracking):
        raise ValueError('Tracking numbers must be at most 100 characters with no control characters.')
    return expected, tracking or None


def save_delivery(order_id, form):
    expected, tracking = delivery_fields(form)
    with database(transaction=True) as (_, cursor):
        # Same parent lock as cancellation and fulfillment: edits cannot revive a cancelled delivery.
        cursor.execute('SELECT order_id,order_status,order_date FROM customer_orders WHERE order_id=%s FOR UPDATE', (order_id,))
        order = cursor.fetchone()
        if order is None:
            abort(404)
        cursor.execute('''SELECT delivery_id,delivery_status,expected_delivery_date,tracking_number,shipped_date
                          FROM deliveries WHERE order_id=%s FOR UPDATE''', (order_id,))
        delivery = cursor.fetchone() or {}
        if order['order_status'] in {'CANCELLED', 'DELIVERED'} or delivery.get('delivery_status') in {'CANCELLED', 'DELIVERED'}:
            raise ValueError('Cancelled and delivered orders have read-only delivery records.')
        if (form.get('expected_order_status') != order['order_status']
                or form.get('expected_delivery_id') != str(delivery.get('delivery_id', 0))
                or form.get('expected_tracking', '') != (delivery.get('tracking_number') or '')
                or form.get('expected_date', '') != str(delivery.get('expected_delivery_date') or '')):
            raise ValueError('This order or delivery changed. Reload before saving.')
        if expected and expected < order['order_date'].date():
            raise ValueError('Expected delivery cannot be before the order date.')
        if expected and delivery.get('shipped_date') and expected < delivery['shipped_date']:
            raise ValueError('Expected delivery cannot be before the shipment date.')
        if delivery:
            cursor.execute('UPDATE deliveries SET expected_delivery_date=%s,tracking_number=%s WHERE delivery_id=%s',
                           (expected, tracking, delivery['delivery_id']))
        else:
            if order['order_status'] == 'SHIPPED':
                raise ValueError('This shipped order has no delivery record. Review the existing data before editing.')
            cursor.execute("INSERT INTO deliveries (order_id,delivery_status,expected_delivery_date,tracking_number) VALUES (%s,'PENDING',%s,%s)",
                           (order_id, expected, tracking))


@deliveries.route('/admin/deliveries')
@admin_required
def index():
    status = request.args.get('status', '')
    if status and status not in VALID_TRANSITIONS:
        abort(400)
    with database() as (_, cursor):
        cursor.execute(DELIVERY_SELECT + " WHERE (%s='' OR co.order_status=%s) ORDER BY co.order_date DESC,co.order_id DESC", (status, status))
        records = cursor.fetchall()
    return render_template('admin/deliveries.html', orders=records, status=status, statuses=VALID_TRANSITIONS)


@deliveries.route('/admin/orders/<int:order_id>/delivery', methods=['GET', 'POST'])
@admin_required
def manage(order_id):
    error = None
    if request.method == 'POST':
        try:
            save_delivery(order_id, request.form)
            flash('Delivery details saved. Use the order status controls to record shipment or completion.', 'success')
            return redirect(url_for('deliveries.manage', order_id=order_id))
        except ValueError as exc:
            error = str(exc)
        except mysql.connector.IntegrityError:
            error = 'That tracking number is already assigned, or the delivery changed. Reload and check your entry.'
    order = load_delivery(order_id)
    editable = order['order_status'] not in {'CANCELLED', 'DELIVERED'} and order['delivery_status'] not in {'CANCELLED', 'DELIVERED'}
    return render_template('admin/delivery.html', order=order, editable=editable, error=error,
                           fields=request.form if error else order), (400 if error else 200)


@deliveries.route('/orders/<int:order_id>/delivery')
@customer_login_required
def customer(order_id):
    return render_template('delivery.html', order=load_delivery(order_id, customer=session['customer_id']))
