"""Authentication uses existing customer and employee tables; demo access is explicit."""
from collections import OrderedDict
from functools import wraps
import secrets
from threading import Lock
from time import monotonic

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from db import database

auth = Blueprint('auth', __name__)
ADMIN_ROLES = {'manager', 'admin'}
EMPLOYEE_ROLES = ADMIN_ROLES | {'staff'}
_dummy_hash = generate_password_hash(secrets.token_urlsafe(32))
_attempts = OrderedDict()
_attempts_lock = Lock()


def current_customer_id():
    if session.get('employee_id'):
        return None
    return session.get('customer_id', 1 if current_app.config['DEMO_MODE'] else None)


def customer_login_required(view):
    """Sensitive account actions require a real login, even in demo mode."""
    @wraps(view)
    def protected(*args, **kwargs):
        if session.get('employee_id'):
            abort(403)
        if not session.get('customer_id'):
            flash('Sign in as a customer to access this account page.', 'info')
            return redirect(url_for('auth.login'))
        return view(*args, **kwargs)
    return protected


def password_matches(stored, supplied):
    # Unknown/placeholder hashes are never accepted as plaintext passwords.
    valid_format = isinstance(stored, str) and stored.startswith(('scrypt:', 'pbkdf2:'))
    try:
        matches = check_password_hash(stored if valid_format else _dummy_hash, supplied)
        return bool(valid_format and matches)
    except (ValueError, TypeError):
        return False


def admin_required(view):
    @wraps(view)
    def protected(*args, **kwargs):
        employee_id = session.get('employee_id')
        if not employee_id:
            if session.get('customer_id'):
                abort(403)
            flash('Sign in with a manager account to continue.', 'info')
            return redirect(url_for('auth.login', account='employee'))
        # Roles are re-read for every request, so revoked privileges take effect immediately.
        with database() as (_, cursor):
            cursor.execute('SELECT employee_id, full_name, employee_role, store_id FROM employees WHERE employee_id = %s', (employee_id,))
            employee = cursor.fetchone()
        if employee is None or employee['employee_role'].lower() not in ADMIN_ROLES:
            abort(403)
        g.admin = employee
        return view(*args, **kwargs)
    return protected


def employee_required(view):
    @wraps(view)
    def protected(*args, **kwargs):
        if not session.get('employee_id'):
            if session.get('customer_id'):
                abort(403)
            return redirect(url_for('auth.login', account='employee'))
        with database() as (_, cursor):
            cursor.execute('SELECT employee_id,full_name,employee_role,store_id FROM employees WHERE employee_id=%s', (session['employee_id'],))
            employee = cursor.fetchone()
        if employee is None or employee['employee_role'].lower() not in EMPLOYEE_ROLES:
            abort(403)
        g.employee = employee
        return view(*args, **kwargs)
    return protected


@auth.before_app_request
def require_customer_context():
    endpoints = {'view_cart', 'add_to_cart', 'remove_from_cart', 'update_cart', 'clear_cart',
                 'checkout', 'place_demo_order', 'order_history', 'order_details', 'cancel_order', 'order_success'}
    if request.endpoint in endpoints and current_customer_id() is None:
        flash('Sign in as a customer to access your cart and orders.', 'info')
        return redirect(url_for('auth.login'))


@auth.route('/login', methods=['GET', 'POST'])
def login():
    account = request.values.get('account', 'customer')
    if account not in {'customer', 'employee'}:
        account = 'customer'
    error = None
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        key = request.remote_addr or 'local'
        now = monotonic()
        with _attempts_lock:
            attempts = [t for t in _attempts.get(key, []) if now - t < 900]
            if len(attempts) >= 10:
                response = current_app.make_response((render_template('login.html', account=account, error='Too many sign-in attempts. Try again in 15 minutes.'), 429))
                response.headers['Retry-After'] = '900'
                return response
            _attempts[key] = attempts + [now]
            _attempts.move_to_end(key)
            if len(_attempts) > 1024:
                _attempts.popitem(last=False)
        record = None
        if username and len(username) <= 80 and 1 <= len(password) <= 1024:
            with database() as (_, cursor):
                if account == 'customer':
                    cursor.execute('SELECT customer_id, full_name, password_hash FROM customers WHERE username = %s', (username,))
                else:
                    cursor.execute('SELECT employee_id, full_name, password_hash, employee_role FROM employees WHERE username = %s', (username,))
                record = cursor.fetchone()
        matched = password_matches(record['password_hash'] if record else None, password[:1024])
        if matched and record and (account == 'customer' or record['employee_role'].lower() in EMPLOYEE_ROLES):
            with _attempts_lock:
                _attempts.pop(key, None)
            session.clear()
            session[f'{account}_id'] = record[f'{account}_id']
            session['display_name'] = record['full_name']
            if account == 'employee':
                session['employee_role'] = record['employee_role']
            flash('You are signed in.', 'success')
            if account == 'employee' and record['employee_role'].lower() == 'staff':
                return redirect(url_for('management.staff_home'))
            return redirect(url_for('admin.overview' if account == 'employee' else 'catalog'))
        error = 'Unable to sign in. Check your account type, username, and password.'
    return render_template('login.html', account=account, error=error), (401 if error else 200)


@auth.route('/logout', methods=['POST'])
def logout():
    session.clear()
    flash('You are signed out.', 'success')
    return redirect(url_for('home'))
