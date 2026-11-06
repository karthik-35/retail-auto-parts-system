"""Customer account details and per-session store selection, using existing tables."""
import re

import mysql.connector
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

from auth import customer_login_required
from db import database

customers = Blueprint('customers', __name__)


def text_value(form, name, maximum, minimum=0):
    value = form.get(name, '').strip()
    if not minimum <= len(value) <= maximum:
        raise ValueError(f'Enter {name.replace("_", " ")} using {minimum}–{maximum} characters.')
    return value


def contact_values(form):
    name = text_value(form, 'full_name', 120, 1)
    email = text_value(form, 'email', 150, 3)
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        raise ValueError('Enter a valid email address.')
    phone = text_value(form, 'phone', 20)
    address = text_value(form, 'address', 255, 10)
    return name, email, phone or None, address


def account_credentials(form):
    username = text_value(form, 'username', 80, 3)
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', username):
        raise ValueError('Use letters, numbers, dots, hyphens, or underscores in the username.')
    password = form.get('password', '')
    if not 12 <= len(password) <= 1024:
        raise ValueError('Use a password between 12 and 1024 characters.')
    if password != form.get('confirm_password', ''):
        raise ValueError('The passwords do not match.')
    return username, generate_password_hash(password)


def current_store_id():
    return session.get('selected_store_id', current_app.config['STORE_ID'])


@customers.route('/register', methods=['GET', 'POST'])
def register():
    if session.get('employee_id') or session.get('customer_id'):
        flash('Sign out before creating another customer account.', 'info')
        return redirect(url_for('home'))
    error = None
    values = {key: request.form.get(key, '') for key in ('full_name', 'email', 'phone', 'address', 'username')}
    if request.method == 'POST':
        try:
            contact = contact_values(request.form)
            username, hashed = account_credentials(request.form)
            with database(transaction=True) as (_, cursor):
                cursor.execute('''INSERT INTO customers (full_name, email, phone, address, username, password_hash)
                                  VALUES (%s, %s, %s, %s, %s, %s)''', contact + (username, hashed))
            flash('Customer account created. Sign in to start shopping.', 'success')
            return redirect(url_for('auth.login'))
        except ValueError as exc:
            error = str(exc)
        except mysql.connector.IntegrityError:
            error = 'That username or email is already in use. Sign in or choose different account details.'
    return render_template('customer_account.html', registering=True, values=values, error=error), (400 if error else 200)


@customers.route('/account', methods=['GET', 'POST'])
@customer_login_required
def account():
    error = None
    if request.method == 'POST':
        try:
            values = contact_values(request.form)
            with database(transaction=True) as (_, cursor):
                cursor.execute('SELECT customer_id FROM customers WHERE customer_id=%s FOR UPDATE', (session['customer_id'],))
                if cursor.fetchone() is None:
                    abort(404)
                cursor.execute('UPDATE customers SET full_name=%s, email=%s, phone=%s, address=%s WHERE customer_id=%s',
                               values + (session['customer_id'],))
            session['display_name'] = values[0]
            flash('Contact details saved for future purchases. Existing orders keep their delivery addresses.', 'success')
            return redirect(url_for('customers.account'))
        except ValueError as exc:
            error = str(exc)
        except mysql.connector.IntegrityError:
            error = 'That email is already in use. Check your contact details.'
    with database() as (_, cursor):
        cursor.execute('SELECT full_name, email, phone, address, username FROM customers WHERE customer_id=%s', (session['customer_id'],))
        values = cursor.fetchone()
        if values is None:
            abort(404)
    if request.method == 'POST':
        values.update({key: request.form.get(key, '') for key in ('full_name', 'email', 'phone', 'address')})
    return render_template('customer_account.html', registering=False, values=values, error=error), (400 if error else 200)


@customers.route('/stores', methods=['GET', 'POST'])
def choose_store():
    if request.method == 'POST':
        value = request.form.get('store_id', '')
        if not value.isascii() or not value.isdecimal() or len(value) > 10 or not 1 <= int(value) <= 2147483647:
            abort(400)
        store_id = int(value)
        with database() as (_, cursor):
            cursor.execute('SELECT store_id FROM stores WHERE store_id=%s', (store_id,))
            if cursor.fetchone() is None:
                abort(404)
        if store_id != current_store_id():
            session['selected_store_id'] = store_id
            session.pop('cart', None)
            session.pop('checkout_token', None)
            session.pop('checkout_prices', None)
            flash('Store selected. Your cart was cleared because availability differs by store.', 'info')
        return redirect(url_for('catalog'))
    with database() as (_, cursor):
        cursor.execute('SELECT store_id, store_name, street_address, city, state_code, phone FROM stores ORDER BY store_id')
        stores = cursor.fetchall()
    return render_template('stores.html', stores=stores)
