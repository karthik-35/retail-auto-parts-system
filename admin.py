"""Manager-only administration, using the project's existing relational schema."""
from decimal import Decimal, InvalidOperation

import mysql.connector
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from auth import admin_required
from db import database
from orders import VALID_TRANSITIONS, transition_order, load_order
from returns import RETURN_STATUSES, review_return

admin = Blueprint('admin', __name__, url_prefix='/admin')


def integer(value, minimum=0, maximum=2147483647):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError('Enter a valid whole number.') from None
    if not minimum <= number <= maximum:
        raise ValueError(f'Enter a whole number between {minimum} and {maximum}.')
    return number


def text_field(name, maximum, required=True):
    value = request.form.get(name, '').strip()
    if (required and not value) or len(value) > maximum:
        raise ValueError(f'Check {name.replace("_", " ")} (maximum {maximum} characters).')
    return value


@admin.route('')
@admin.route('/')
@admin_required
def overview():
    with database() as (_, cursor):
        cursor.execute('SELECT COUNT(*) AS count FROM parts')
        products = cursor.fetchone()['count']
        cursor.execute('SELECT COUNT(*) AS count, COALESCE(SUM(quantity_on_hand), 0) AS units, COALESCE(SUM(quantity_on_hand <= reorder_level), 0) AS low FROM inventory')
        inventory = cursor.fetchone()
        cursor.execute('SELECT order_status, COUNT(*) AS count FROM customer_orders GROUP BY order_status')
        statuses = cursor.fetchall()
        cursor.execute("SELECT COALESCE(SUM(oi.quantity * oi.unit_price_at_order), 0) AS total FROM order_items oi JOIN customer_orders co ON co.order_id = oi.order_id WHERE co.order_status <> 'CANCELLED'")
        value = cursor.fetchone()['total']
    return render_template('admin/overview.html', products=products, inventory=inventory, statuses=statuses, value=value)


@admin.route('/orders')
@admin_required
def orders():
    status = request.args.get('status', '')
    if status not in VALID_TRANSITIONS:
        status = ''
    with database() as (_, cursor):
        cursor.execute('''
            SELECT co.order_id, co.order_date, co.order_status, co.store_id, c.full_name,
                   COALESCE(SUM(oi.quantity * oi.unit_price_at_order), 0) AS total
            FROM customer_orders co JOIN customers c ON c.customer_id = co.customer_id
            LEFT JOIN order_items oi ON oi.order_id = co.order_id
            WHERE (%s = '' OR co.order_status = %s)
            GROUP BY co.order_id, co.order_date, co.order_status, co.store_id, c.full_name
            ORDER BY co.order_date DESC, co.order_id DESC
        ''', (status, status))
        records = cursor.fetchall()
    return render_template('admin/orders.html', orders=records, status=status, statuses=VALID_TRANSITIONS)


@admin.route('/orders/<int:order_id>')
@admin_required
def order_details(order_id):
    order, items, total = load_order(order_id, admin=True)
    return render_template('admin/order.html', order=order, items=items, total=total,
                           transitions=VALID_TRANSITIONS.get(order['order_status'], ()))


@admin.route('/orders/<int:order_id>/status', methods=['POST'])
@admin_required
def update_status(order_id):
    try:
        with database(transaction=True) as (_, cursor):
            cursor.execute('SELECT order_id, store_id, order_status FROM customer_orders WHERE order_id = %s FOR UPDATE', (order_id,))
            order = cursor.fetchone()
            if order is None:
                abort(404)
            transition_order(cursor, order, request.form.get('status', ''))
        flash('Order status updated.', 'success')
    except ValueError as error:
        flash(str(error), 'warning')
    return redirect(url_for('admin.order_details', order_id=order_id))


@admin.route('/products')
@admin_required
def products():
    with database() as (_, cursor):
        cursor.execute('SELECT p.part_id, p.part_name, p.part_number, p.part_condition, p.price, s.supplier_name FROM parts p JOIN suppliers s ON s.supplier_id = p.supplier_id ORDER BY p.part_name')
        records = cursor.fetchall()
    return render_template('admin/products.html', products=records)


@admin.route('/products/new', methods=['GET', 'POST'])
@admin.route('/products/<int:part_id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_product(part_id=None):
    error = None
    if request.method == 'POST':
        try:
            name = text_field('part_name', 150)
            number = text_field('part_number', 50)
            description = text_field('description', 10000, required=False)
            condition = request.form.get('part_condition')
            if condition not in {'NEW', 'REBUILT'}:
                raise ValueError('Choose a valid product condition.')
            supplier = integer(request.form.get('supplier_id'), 1)
            try:
                price = Decimal(request.form.get('price', ''))
                if not price.is_finite() or not Decimal('0') <= price <= Decimal('99999999.99') or price != price.quantize(Decimal('0.01')):
                    raise InvalidOperation
            except InvalidOperation:
                raise ValueError('Enter a non-negative price with at most two decimal places.') from None
            with database(transaction=True) as (_, cursor):
                cursor.execute('SELECT supplier_id FROM suppliers WHERE supplier_id = %s', (supplier,))
                if cursor.fetchone() is None:
                    raise ValueError('Choose an existing supplier.')
                values = (supplier, number, name, description, condition, price)
                if part_id is None:
                    cursor.execute('INSERT INTO parts (supplier_id, part_number, part_name, description, part_condition, price) VALUES (%s, %s, %s, %s, %s, %s)', values)
                else:
                    cursor.execute('SELECT part_id FROM parts WHERE part_id = %s FOR UPDATE', (part_id,))
                    if cursor.fetchone() is None:
                        abort(404)
                    cursor.execute('UPDATE parts SET supplier_id = %s, part_number = %s, part_name = %s, description = %s, part_condition = %s, price = %s WHERE part_id = %s', values + (part_id,))
            flash('Product saved. Set its stock on the inventory page.', 'success')
            return redirect(url_for('admin.products'))
        except ValueError as exc:
            error = str(exc)
        except mysql.connector.IntegrityError:
            error = 'That part number is already in use, or a related record changed. Check the product and try again.'
    with database() as (_, cursor):
        cursor.execute('SELECT supplier_id, supplier_name FROM suppliers ORDER BY supplier_name')
        suppliers = cursor.fetchall()
        product = {}
        if part_id is not None:
            cursor.execute('SELECT part_id, supplier_id, part_number, part_name, description, part_condition, price FROM parts WHERE part_id = %s', (part_id,))
            product = cursor.fetchone()
            if product is None:
                abort(404)
    if request.method == 'POST':
        product = request.form.to_dict()
    return render_template('admin/product_form.html', product=product, part_id=part_id, suppliers=suppliers, error=error), (400 if error else 200)


@admin.route('/inventory', methods=['GET', 'POST'])
@admin_required
def inventory():
    if request.method == 'POST':
        try:
            store_id = integer(request.form.get('store_id'), 1)
            part_id = integer(request.form.get('part_id'), 1)
            quantity = integer(request.form.get('quantity_on_hand'), 0, 1000000)
            reorder = integer(request.form.get('reorder_level'), 0, 1000000)
            expected = request.form.get('expected_quantity', '')
            expected_reorder = request.form.get('expected_reorder', '')
            with database(transaction=True) as (_, cursor):
                cursor.execute('SELECT quantity_on_hand, reorder_level FROM inventory WHERE store_id = %s AND part_id = %s FOR UPDATE', (store_id, part_id))
                record = cursor.fetchone()
                if record:
                    if expected == '' or expected_reorder == '' or integer(expected) != record['quantity_on_hand'] or integer(expected_reorder) != record['reorder_level']:
                        raise ValueError('Stock changed since this page loaded. Review the current values and try again.')
                    cursor.execute('UPDATE inventory SET quantity_on_hand = %s, reorder_level = %s WHERE store_id = %s AND part_id = %s', (quantity, reorder, store_id, part_id))
                else:
                    if expected != '':
                        raise ValueError('The inventory record changed. Reload before saving.')
                    cursor.execute('INSERT INTO inventory (store_id, part_id, quantity_on_hand, reorder_level) VALUES (%s, %s, %s, %s)', (store_id, part_id, quantity, reorder))
            flash('Inventory saved.', 'success')
        except ValueError as error:
            flash(str(error), 'warning')
        except mysql.connector.IntegrityError:
            flash('Choose an existing store and product. If stock was just added, reload the page.', 'warning')
        return redirect(url_for('admin.inventory'))
    with database() as (_, cursor):
        cursor.execute('SELECT i.store_id, i.part_id, i.quantity_on_hand, i.reorder_level, s.store_name, p.part_name, p.part_number FROM inventory i JOIN stores s ON s.store_id = i.store_id JOIN parts p ON p.part_id = i.part_id ORDER BY s.store_id, p.part_name')
        records = cursor.fetchall()
        cursor.execute('SELECT store_id, store_name FROM stores ORDER BY store_name')
        stores = cursor.fetchall()
        cursor.execute('SELECT part_id, part_name, part_number FROM parts ORDER BY part_name')
        products = cursor.fetchall()
    return render_template('admin/inventory.html', inventory=records, stores=stores, products=products)


@admin.route('/contacts')
@admin_required
def contacts():
    with database() as (_, cursor):
        cursor.execute('SELECT customer_id, full_name, email, phone FROM customers ORDER BY full_name')
        customers = cursor.fetchall()
        cursor.execute('SELECT supplier_id, supplier_name, contact_email, phone FROM suppliers ORDER BY supplier_name')
        suppliers = cursor.fetchall()
    return render_template('admin/contacts.html', customers=customers, suppliers=suppliers)


@admin.route('/returns')
@admin_required
def returns():
    status = request.args.get('status', 'REQUESTED')
    if status not in RETURN_STATUSES:
        status = ''
    with database() as (_, cursor):
        cursor.execute('''
            SELECT cr.return_id, cr.order_id, cr.return_date, cr.quantity, cr.reason,
                   cr.return_status, co.order_status, co.store_id, c.full_name,
                   p.part_name, p.part_number
            FROM customer_returns cr JOIN customer_orders co ON co.order_id = cr.order_id
            JOIN customers c ON c.customer_id = co.customer_id
            JOIN parts p ON p.part_id = cr.part_id
            WHERE (%s = '' OR cr.return_status = %s)
            ORDER BY cr.return_date DESC, cr.return_id DESC
        ''', (status, status))
        records = cursor.fetchall()
    return render_template('admin/returns.html', returns=records, status=status, statuses=RETURN_STATUSES)


@admin.route('/returns/<int:return_id>/review', methods=['POST'])
@admin_required
def decide_return(return_id):
    try:
        target = request.form.get('decision', '')
        review_return(return_id, target)
        flash('Return approved. Inventory restored to the original store.' if target == 'APPROVED'
              else 'Return rejected. Inventory was not changed.', 'success')
    except ValueError as error:
        flash(str(error), 'warning')
    return redirect(url_for('admin.returns', status=''))
