"""Manager purchase orders and atomic, whole-order inventory receiving."""
from decimal import Decimal
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from auth import ADMIN_ROLES, admin_required
from db import database

purchasing = Blueprint('purchasing', __name__, url_prefix='/admin/supplier-orders')
STATUSES = ('PLACED', 'RECEIVED', 'CANCELLED')
MAX_LINES = 100
MAX_QUANTITY = 1000000


def number(value, label, minimum=1, maximum=2147483647):
    if (not isinstance(value, str) or not value.isascii() or not value.isdecimal()
            or len(value) > 10 or not minimum <= int(value) <= maximum):
        raise ValueError(f'Enter a valid {label} between {minimum} and {maximum}.')
    return int(value)


def parse_order(form):
    supplier = number(form.get('supplier_id'), 'supplier')
    store = number(form.get('store_id'), 'store')
    try:
        version = number(form.get('creation_version'), 'form version', minimum=0)
    except ValueError:
        raise ValueError('This order form expired. Load parts again before submitting.') from None
    selected = form.getlist('part_id')
    if not 1 <= len(selected) <= MAX_LINES:
        raise ValueError(f'Select between 1 and {MAX_LINES} different parts.')
    lines, seen = [], set()
    for selected_id in selected:
        part_id = number(selected_id, 'part')
        if part_id in seen:
            raise ValueError('Each part can appear only once in a purchase order.')
        seen.add(part_id)
        quantity = number(form.get(f'quantity_{part_id}'), 'quantity', maximum=MAX_QUANTITY)
        cost = form.get(f'unit_cost_{part_id}', '').strip()
        if not re.fullmatch(r'[0-9]{1,8}(?:\.[0-9]{1,2})?', cost):
            raise ValueError('Enter a supplier unit cost from 0 to 99999999.99, with at most two decimal places.')
        lines.append((part_id, quantity, Decimal(cost).quantize(Decimal('0.01'))))
    return supplier, store, version, sorted(lines)


def create_order(employee_id, supplier_id, store_id, version, lines):
    with database(transaction=True) as (_, cursor):
        # Serialize this manager's creation forms without adding a token column/table.
        cursor.execute('SELECT employee_id, employee_role FROM employees WHERE employee_id = %s FOR UPDATE',
                       (employee_id,))
        employee = cursor.fetchone()
        if employee is None or employee['employee_role'].lower() not in ADMIN_ROLES:
            abort(403)
        cursor.execute('''
            SELECT supplier_order_id FROM supplier_orders WHERE placed_by_employee_id = %s
            ORDER BY supplier_order_id DESC LIMIT 1 FOR UPDATE
        ''', (employee_id,))
        latest = cursor.fetchone()
        if version != (latest['supplier_order_id'] if latest else 0):
            raise ValueError('This form was already used or another purchase order was created. Start a new order to continue.')
        cursor.execute('SELECT supplier_id FROM suppliers WHERE supplier_id = %s FOR SHARE', (supplier_id,))
        if cursor.fetchone() is None:
            raise ValueError('Choose an existing supplier.')
        cursor.execute('SELECT store_id FROM stores WHERE store_id = %s FOR SHARE', (store_id,))
        if cursor.fetchone() is None:
            raise ValueError('Choose an existing receiving store.')
        for part_id, _, _ in lines:
            cursor.execute('SELECT supplier_id FROM parts WHERE part_id = %s FOR SHARE', (part_id,))
            part = cursor.fetchone()
            if part is None or part['supplier_id'] != supplier_id:
                raise ValueError('Every selected part must belong to the chosen supplier. Reload the parts list.')
        cursor.execute('''
            INSERT INTO supplier_orders (supplier_id, store_id, placed_by_employee_id, order_status)
            VALUES (%s, %s, %s, 'PLACED')
        ''', (supplier_id, store_id, employee_id))
        order_id = cursor.lastrowid
        for part_id, quantity, cost in lines:
            cursor.execute('''
                INSERT INTO supplier_order_items (supplier_order_id, part_id, quantity, unit_cost)
                VALUES (%s, %s, %s, %s)
            ''', (order_id, part_id, quantity, cost))
    return order_id


def change_status(order_id, target):
    if target not in {'RECEIVED', 'CANCELLED'}:
        raise ValueError('Choose receive or cancel.')
    with database(transaction=True) as (_, cursor):
        cursor.execute('''
            SELECT supplier_order_id, store_id, order_status FROM supplier_orders
            WHERE supplier_order_id = %s FOR UPDATE
        ''', (order_id,))
        order = cursor.fetchone()
        if order is None:
            abort(404)
        if order['order_status'] != 'PLACED':
            raise ValueError('Only placed purchase orders can be received or cancelled. No changes were made.')
        if target == 'RECEIVED':
            cursor.execute('''
                SELECT part_id, quantity FROM supplier_order_items
                WHERE supplier_order_id = %s ORDER BY part_id FOR UPDATE
            ''', (order_id,))
            lines = cursor.fetchall()
            if not lines or any(line['quantity'] <= 0 for line in lines):
                raise ValueError('This order has no valid items to receive. Review its order lines first.')
            for line in lines:
                # Atomic addition also handles two different orders receiving the same part.
                # Preserve existing reorder levels; new stock rows use the schema default.
                cursor.execute('''
                    INSERT INTO inventory (store_id, part_id, quantity_on_hand)
                    VALUES (%s, %s, %s)
                    ON DUPLICATE KEY UPDATE quantity_on_hand = quantity_on_hand + %s
                ''', (order['store_id'], line['part_id'], line['quantity'], line['quantity']))
        cursor.execute('''
            UPDATE supplier_orders SET order_status = %s
            WHERE supplier_order_id = %s AND order_status = 'PLACED'
        ''', (target, order_id))
        if cursor.rowcount != 1:
            raise ValueError('The purchase order changed. No changes were saved; refresh and try again.')


@purchasing.route('')
@admin_required
def index():
    status = request.args.get('status', '')
    if status not in STATUSES:
        status = ''
    with database() as (_, cursor):
        cursor.execute('''
            SELECT so.supplier_order_id, so.order_date, so.order_status,
                   s.supplier_name, st.store_name,
                   COALESCE(SUM(soi.quantity * soi.unit_cost), 0) AS total
            FROM supplier_orders so JOIN suppliers s ON s.supplier_id = so.supplier_id
            JOIN stores st ON st.store_id = so.store_id
            LEFT JOIN supplier_order_items soi ON soi.supplier_order_id = so.supplier_order_id
            WHERE (%s = '' OR so.order_status = %s)
            GROUP BY so.supplier_order_id, so.order_date, so.order_status, s.supplier_name, st.store_name
            ORDER BY so.order_date DESC, so.supplier_order_id DESC
        ''', (status, status))
        orders = cursor.fetchall()
    return render_template('admin/supplier_orders.html', orders=orders, status=status, statuses=STATUSES)


@purchasing.route('/new', methods=['GET', 'POST'])
@admin_required
def create():
    error = None
    if request.method == 'POST':
        try:
            supplier, store, version, lines = parse_order(request.form)
            order_id = create_order(g.admin['employee_id'], supplier, store, version, lines)
            flash('Purchase order created. Receive it when all ordered items arrive.', 'success')
            return redirect(url_for('purchasing.details', order_id=order_id))
        except ValueError as exc:
            error = str(exc)
    values = request.form if request.method == 'POST' else request.args
    supplier_value = values.get('supplier_id', '')
    try:
        supplier_id = number(supplier_value, 'supplier')
    except ValueError:
        supplier_id = 0
    with database() as (_, cursor):
        cursor.execute('SELECT supplier_id, supplier_name FROM suppliers ORDER BY supplier_name')
        suppliers = cursor.fetchall()
        cursor.execute('SELECT store_id, store_name FROM stores ORDER BY store_name')
        stores = cursor.fetchall()
        cursor.execute('SELECT part_id, part_name, part_number FROM parts WHERE supplier_id = %s ORDER BY part_name, part_id', (supplier_id,))
        parts = cursor.fetchall()
        cursor.execute('SELECT supplier_order_id FROM supplier_orders WHERE placed_by_employee_id = %s ORDER BY supplier_order_id DESC LIMIT 1',
                       (g.admin['employee_id'],))
        latest = cursor.fetchone()
    version = values.get('creation_version', '') if request.method == 'POST' else (latest['supplier_order_id'] if latest else 0)
    return render_template('admin/supplier_order_form.html', suppliers=suppliers, stores=stores, parts=parts,
                           supplier_id=supplier_id, store_id=values.get('store_id', str(g.admin['store_id'])),
                           creation_version=version, selected=values.getlist('part_id'), values=values, error=error), (400 if error else 200)


@purchasing.route('/<int:order_id>')
@admin_required
def details(order_id):
    with database() as (_, cursor):
        cursor.execute('''
            SELECT so.supplier_order_id, so.order_date, so.order_status, so.store_id,
                   s.supplier_name, st.store_name, st.street_address, st.city, st.state_code,
                   e.full_name AS placed_by_name
            FROM supplier_orders so JOIN suppliers s ON s.supplier_id = so.supplier_id
            JOIN stores st ON st.store_id = so.store_id
            LEFT JOIN employees e ON e.employee_id = so.placed_by_employee_id
            WHERE so.supplier_order_id = %s
        ''', (order_id,))
        order = cursor.fetchone()
        if order is None:
            abort(404)
        cursor.execute('''
            SELECT p.part_name, p.part_number, soi.quantity, soi.unit_cost,
                   soi.quantity * soi.unit_cost AS subtotal
            FROM supplier_order_items soi JOIN parts p ON p.part_id = soi.part_id
            WHERE soi.supplier_order_id = %s ORDER BY soi.part_id
        ''', (order_id,))
        items = cursor.fetchall()
    total = sum((item['subtotal'] for item in items), Decimal('0.00'))
    return render_template('admin/supplier_order.html', order=order, items=items, total=total)


@purchasing.route('/<int:order_id>/receive', methods=['POST'])
@admin_required
def receive(order_id):
    try:
        change_status(order_id, 'RECEIVED')
        flash('Delivery received. All ordered quantities were added to the receiving store.', 'success')
    except ValueError as error:
        flash(str(error), 'warning')
    return redirect(url_for('purchasing.details', order_id=order_id))


@purchasing.route('/<int:order_id>/cancel', methods=['POST'])
@admin_required
def cancel(order_id):
    try:
        change_status(order_id, 'CANCELLED')
        flash('Purchase order cancelled. Inventory was not changed.', 'success')
    except ValueError as error:
        flash(str(error), 'warning')
    return redirect(url_for('purchasing.details', order_id=order_id))
