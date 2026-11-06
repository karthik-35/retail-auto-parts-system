"""Store expansion and employee administration without deleting historical records."""
import re

import mysql.connector
from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from auth import ADMIN_ROLES, admin_required, employee_required
from customers import account_credentials, text_value
from db import database
from purchasing import number

management = Blueprint('management', __name__)
ROLES = ('Staff', 'Manager', 'Admin', 'Inactive')


def lock_personnel(cursor):
    # Serialize role changes so concurrent removals cannot remove the last manager.
    cursor.execute('SELECT employee_id, employee_role, store_id FROM employees ORDER BY employee_id FOR UPDATE')
    employees = cursor.fetchall()
    actor = next((row for row in employees if row['employee_id'] == session['employee_id']), None)
    if actor is None or actor['employee_role'].lower() not in ADMIN_ROLES:
        abort(403)
    return employees


def check_role_change(employees, employee, role):
    if employee['employee_id'] == session['employee_id'] and role.lower() not in ADMIN_ROLES:
        raise ValueError('You cannot remove your own manager access. Ask another manager to make that change.')
    if employee['employee_role'].lower() in ADMIN_ROLES and role.lower() not in ADMIN_ROLES:
        if not any(row['employee_id'] != employee['employee_id'] and row['employee_role'].lower() in ADMIN_ROLES for row in employees):
            raise ValueError('At least one active manager must remain.')


def check_employee_version(employee):
    if (request.form.get('expected_role') != employee['employee_role']
            or request.form.get('expected_store') != str(employee['store_id'])):
        raise ValueError('This employee changed since the page loaded. Reload before saving.')


@management.route('/admin/employees')
@admin_required
def employees():
    with database() as (_, cursor):
        cursor.execute('''SELECT e.employee_id, e.full_name, e.username, e.email, e.employee_role, e.store_id, s.store_name
                          FROM employees e JOIN stores s ON s.store_id=e.store_id ORDER BY e.full_name, e.employee_id''')
        records = cursor.fetchall()
    return render_template('admin/employees.html', employees=records)


@management.route('/admin/employees/new', methods=['GET', 'POST'])
@management.route('/admin/employees/<int:employee_id>/edit', methods=['GET', 'POST'])
@admin_required
def employee_form(employee_id=None):
    error = None
    if request.method == 'POST':
        try:
            name = text_value(request.form, 'full_name', 120, 1)
            email = text_value(request.form, 'email', 150, 3)
            username = text_value(request.form, 'username', 80, 3)
            if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email) or not re.fullmatch(r'[A-Za-z0-9_.-]+', username):
                raise ValueError('Enter a valid email and a username using letters, numbers, dots, hyphens, or underscores.')
            store = number(request.form.get('store_id'), 'store')
            role = request.form.get('employee_role', '')
            if role not in ROLES or (employee_id is None and role == 'Inactive'):
                raise ValueError('Choose a valid employee role.')
            hashed = None
            if employee_id is None or request.form.get('password') or request.form.get('confirm_password'):
                _, hashed = account_credentials(request.form)
            with database(transaction=True) as (_, cursor):
                records = lock_personnel(cursor)
                employee = next((row for row in records if row['employee_id'] == employee_id), None)
                if employee_id is not None:
                    if employee is None:
                        abort(404)
                    check_employee_version(employee)
                    check_role_change(records, employee, role)
                cursor.execute('SELECT store_id FROM stores WHERE store_id=%s FOR SHARE', (store,))
                if cursor.fetchone() is None:
                    raise ValueError('Choose an existing store.')
                values = (name, email, username, store, role)
                if employee_id is None:
                    cursor.execute('''INSERT INTO employees (full_name,email,username,store_id,employee_role,password_hash)
                                      VALUES (%s,%s,%s,%s,%s,%s)''', values + (hashed,))
                else:
                    cursor.execute('UPDATE employees SET full_name=%s,email=%s,username=%s,store_id=%s,employee_role=%s WHERE employee_id=%s',
                                   values + (employee_id,))
                    if hashed:
                        cursor.execute('UPDATE employees SET password_hash=%s WHERE employee_id=%s', (hashed, employee_id))
            flash('Employee saved. Inactive employees cannot sign in or use an existing store session.', 'success')
            return redirect(url_for('management.employees'))
        except ValueError as exc:
            error = str(exc)
        except mysql.connector.IntegrityError:
            error = 'That username or email is already in use, or the selected store changed.'
    with database() as (_, cursor):
        cursor.execute('SELECT store_id,store_name FROM stores ORDER BY store_id')
        stores = cursor.fetchall()
        employee = {}
        if employee_id is not None:
            cursor.execute('SELECT employee_id,full_name,email,username,store_id,employee_role FROM employees WHERE employee_id=%s', (employee_id,))
            employee = cursor.fetchone()
            if employee is None:
                abort(404)
    expected_role, expected_store = employee.get('employee_role', ''), employee.get('store_id', '')
    if request.method == 'POST':
        employee = {key: request.form.get(key, '') for key in ('full_name', 'email', 'username', 'store_id', 'employee_role')}
        expected_role, expected_store = request.form.get('expected_role', ''), request.form.get('expected_store', '')
    return render_template('admin/employee_form.html', employee=employee, employee_id=employee_id, stores=stores, roles=ROLES,
                           expected_role=expected_role, expected_store=expected_store, error=error), (400 if error else 200)


@management.route('/admin/employees/<int:employee_id>/deactivate', methods=['POST'])
@admin_required
def deactivate(employee_id):
    try:
        with database(transaction=True) as (_, cursor):
            records = lock_personnel(cursor)
            employee = next((row for row in records if row['employee_id'] == employee_id), None)
            if employee is None:
                abort(404)
            check_employee_version(employee)
            check_role_change(records, employee, 'Inactive')
            cursor.execute("UPDATE employees SET employee_role='Inactive' WHERE employee_id=%s", (employee_id,))
        flash('Employee deactivated. The record and purchase-order history were retained.', 'success')
    except ValueError as exc:
        flash(str(exc), 'warning')
    return redirect(url_for('management.employees'))


@management.route('/admin/stores')
@admin_required
def stores():
    with database() as (_, cursor):
        cursor.execute('SELECT store_id,store_name,street_address,city,state_code,phone FROM stores ORDER BY store_id')
        records = cursor.fetchall()
    return render_template('admin/stores.html', stores=records)


@management.route('/admin/stores/new', methods=['GET', 'POST'])
@management.route('/admin/stores/<int:store_id>/edit', methods=['GET', 'POST'])
@admin_required
def store_form(store_id=None):
    error = None
    fields = ('store_name', 'street_address', 'city', 'state_code', 'phone')
    if request.method == 'POST':
        try:
            values = tuple(text_value(request.form, key, maximum, minimum) for key, maximum, minimum in
                           [('store_name',100,1), ('street_address',200,1), ('city',100,1), ('state_code',2,2), ('phone',20,0)])
            if not re.fullmatch('[A-Za-z]{2}', values[3]):
                raise ValueError('Use a two-letter state code.')
            values = values[:3] + (values[3].upper(), values[4] or None)
            version = number(request.form.get('creation_version', '0'), 'form version', minimum=0)
            with database(transaction=True) as (_, cursor):
                lock_personnel(cursor)
                cursor.execute('SELECT store_id FROM stores ORDER BY store_id FOR UPDATE')
                records = cursor.fetchall()
                if store_id is None:
                    if version != max((row['store_id'] for row in records), default=0):
                        raise ValueError('Store list changed or this form was already used. Reload to add another store.')
                    cursor.execute('INSERT INTO stores (store_name,street_address,city,state_code,phone) VALUES (%s,%s,%s,%s,%s)', values)
                else:
                    if not any(row['store_id'] == store_id for row in records):
                        abort(404)
                    cursor.execute('UPDATE stores SET store_name=%s,street_address=%s,city=%s,state_code=%s,phone=%s WHERE store_id=%s', values+(store_id,))
            flash('Store saved. Use Inventory or Supplier orders to stock the location.', 'success')
            return redirect(url_for('management.stores'))
        except ValueError as exc:
            error = str(exc)
    with database() as (_, cursor):
        cursor.execute('SELECT MAX(store_id) AS latest FROM stores')
        version = cursor.fetchone()['latest'] or 0
        store = {}
        if store_id is not None:
            cursor.execute('SELECT store_name,street_address,city,state_code,phone FROM stores WHERE store_id=%s', (store_id,))
            store = cursor.fetchone()
            if store is None:
                abort(404)
    if request.method == 'POST':
        store = {key: request.form.get(key, '') for key in fields}
        version = request.form.get('creation_version', '0')
    return render_template('admin/store_form.html', store=store, store_id=store_id, creation_version=version, error=error), (400 if error else 200)


@management.route('/store')
@employee_required
def staff_home():
    with database() as (_, cursor):
        cursor.execute('SELECT store_name,street_address,city,state_code FROM stores WHERE store_id=%s', (g.employee['store_id'],))
        store = cursor.fetchone()
        cursor.execute('''SELECT p.part_name,p.part_number,i.quantity_on_hand,i.reorder_level FROM inventory i
                          JOIN parts p ON p.part_id=i.part_id WHERE i.store_id=%s ORDER BY p.part_name''', (g.employee['store_id'],))
        stock = cursor.fetchall()
        cursor.execute('SELECT order_id,order_date,order_status FROM customer_orders WHERE store_id=%s ORDER BY order_id DESC LIMIT 50', (g.employee['store_id'],))
        orders = cursor.fetchall()
    return render_template('store_home.html', store=store, inventory=stock, orders=orders,
                           manager=g.employee['employee_role'].lower() in ADMIN_ROLES)
