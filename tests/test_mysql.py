"""Opt-in real-MySQL tests; run only through scripts/run_mysql_tests.py."""
import os
import re
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

from werkzeug.security import generate_password_hash
os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app
from auth import _attempts
from db import database


@unittest.skipUnless(os.getenv('RUN_MYSQL_TESTS') == '1', 'Run scripts/run_mysql_tests.py for isolated MySQL tests')
class MySQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        name = os.environ.get('TEST_MYSQL_DATABASE', '')
        if not re.fullmatch(r'retail_auto_parts_test_[a-f0-9]{12}', name) or app.config['MYSQL_DATABASE'] != name:
            raise RuntimeError('Refusing tests outside the isolated generated schema.')
        cls.context = app.app_context()
        cls.context.push()
        cls.password = secrets.token_urlsafe(24)
        hashed = generate_password_hash(cls.password)
        with database(transaction=True) as (_, q):
            q.execute('UPDATE customers SET password_hash=%s WHERE customer_id=1', (hashed,))
            q.execute('UPDATE employees SET password_hash=%s WHERE employee_id=1', (hashed,))
            q.execute("INSERT INTO customers (full_name,email,username,password_hash) VALUES ('Other Test Customer','other@example.invalid','other',%s)", (hashed,))
            cls.other_customer = q.lastrowid
            q.execute("INSERT INTO employees (store_id,full_name,email,username,password_hash,employee_role) VALUES (1,'Test Staff','staff@example.invalid','staff',%s,'Staff')", (hashed,))
            cls.staff = q.lastrowid

    @classmethod
    def tearDownClass(cls):
        cls.context.pop()

    def setUp(self):
        _attempts.clear()
        app.config.update(DEMO_MODE=True, TESTING=True)
        self.client = self.new_client()
        self.part = self.new_part()
        self.addCleanup(app.config.update, DEMO_MODE=True)

    def new_client(self, customer=None, employee=None):
        client = app.test_client()
        with client.session_transaction() as session:
            session['csrf_token'] = 'integration-token'
            if customer:
                session['customer_id'] = customer
            if employee:
                session['employee_id'] = employee
        return client

    def new_part(self, stock=12):
        with database(transaction=True) as (_, q):
            q.execute("INSERT INTO parts (supplier_id,part_number,part_name,part_condition,price) VALUES (1,%s,'Integration Test Part','NEW',12.50)", ('TEST-' + uuid4().hex,))
            part = q.lastrowid
            if stock is not None:
                q.execute('INSERT INTO inventory (store_id,part_id,quantity_on_hand,reorder_level) VALUES (1,%s,%s,2)', (part, stock))
        return part

    def scalar(self, sql, params=()):
        with database() as (_, q):
            q.execute(sql, params)
            return next(iter(q.fetchone().values()))

    def stock(self, part=None):
        return self.scalar('SELECT quantity_on_hand FROM inventory WHERE store_id=1 AND part_id=%s', (part or self.part,))

    def post(self, path, client=None, **data):
        client = client or self.client
        with client.session_transaction() as session:
            token = session.get('csrf_token', 'integration-token')
        return client.post(path, data={'csrf_token': token, **data})

    def prepare_checkout(self, client=None, items=None):
        client = client or self.client
        for part, quantity in (items or [(self.part, 2)]):
            for _ in range(quantity):
                self.assertEqual(self.post(f'/cart/add/{part}', client=client).status_code, 302)
        self.post('/checkout', client=client, shipping_address='123 Synthetic Avenue, Chicago, IL 60601')
        self.assertEqual(client.get('/checkout').status_code, 200)
        with client.session_transaction() as session:
            return session['checkout_token']

    def place_order(self, items=None):
        token = self.prepare_checkout(items=items)
        response = self.post('/checkout/place-order', checkout_token=token)
        self.assertTrue(response.location.endswith('/order-success'), response.location)
        with self.client.session_transaction() as session:
            return session['last_order_id']

    def clone(self, client):
        clone = app.test_client()
        clone.set_cookie(app.config['SESSION_COOKIE_NAME'], client.get_cookie(app.config['SESSION_COOKIE_NAME']).value)
        return clone

    def concurrent_posts(self, path, clients, **data):
        barrier = Barrier(len(clients))
        def send(client):
            barrier.wait(timeout=10)
            return self.post(path, client=client, **data)
        with ThreadPoolExecutor(max_workers=len(clients)) as pool:
            return list(pool.map(send, clients))

    def test_checkout_details_cancel_refresh_and_audit(self):
        order = self.place_order()
        self.assertEqual(self.stock(), 10)
        self.assertEqual(self.client.get('/order-success').status_code, 200)
        details = self.client.get(f'/orders/{order}')
        self.assertIn(b'$25.00', details.data)
        self.assertIn(b'123 Synthetic Avenue', details.data)
        history = self.client.get('/orders').data
        self.assertIn(f'href="/orders/{order}"'.encode(), history)
        response = self.post(f'/orders/{order}/cancel')
        self.assertTrue(response.location.endswith('/orders'))
        self.assertEqual(self.stock(), 12)
        for _ in range(2):
            self.assertNotIn(f'href="/orders/{order}"'.encode(), self.client.get('/orders').data)
        self.assertEqual(self.scalar('SELECT order_status FROM customer_orders WHERE order_id=%s', (order,)), 'CANCELLED')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM order_items WHERE order_id=%s', (order,)), 1)
        self.post(f'/orders/{order}/cancel')
        self.assertEqual(self.stock(), 12)
        self.assertTrue(self.client.get('/order-success').location.endswith('/orders'))

    def test_simultaneous_checkout_creates_one_order_and_one_deduction(self):
        token = self.prepare_checkout()
        clients = [self.clone(self.client), self.clone(self.client)]
        responses = self.concurrent_posts('/checkout/place-order', clients, checkout_token=token)
        self.assertTrue(all(r.status_code == 302 and r.location.endswith('/order-success') for r in responses))
        ids = []
        for client in clients:
            with client.session_transaction() as session:
                ids.append(session['last_order_id'])
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(self.stock(), 10)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM checkout_requests WHERE token=%s', (token,)), 1)

    def test_simultaneous_cancellations_restore_inventory_once(self):
        order = self.place_order()
        responses = self.concurrent_posts(f'/orders/{order}/cancel', [self.clone(self.client), self.clone(self.client)])
        self.assertTrue(all(r.status_code == 302 for r in responses))
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT order_status FROM customer_orders WHERE order_id=%s', (order,)), 'CANCELLED')

    def test_stock_change_before_checkout_rolls_back_entire_order(self):
        second = self.new_part(stock=3)
        token = self.prepare_checkout(items=[(self.part, 2), (second, 2)])
        count = self.scalar('SELECT COUNT(*) FROM customer_orders')
        with database(transaction=True) as (_, q):
            q.execute('UPDATE inventory SET quantity_on_hand=1 WHERE store_id=1 AND part_id=%s', (second,))
        self.post('/checkout/place-order', checkout_token=token)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customer_orders'), count)
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.stock(second), 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM checkout_requests WHERE token=%s', (token,)), 0)
        with self.client.session_transaction() as session:
            self.assertTrue(session['cart'])

    def test_missing_inventory_during_cancel_rolls_back_other_restorations(self):
        order = self.place_order()
        unstocked = self.new_part(stock=None)
        with database(transaction=True) as (_, q):
            q.execute('INSERT INTO order_items (order_id,part_id,quantity,unit_price_at_order) VALUES (%s,%s,1,1.00)', (order, unstocked))
        self.post(f'/orders/{order}/cancel')
        self.assertEqual(self.stock(), 10)
        self.assertEqual(self.scalar('SELECT order_status FROM customer_orders WHERE order_id=%s', (order,)), 'PLACED')

    def test_other_customer_cannot_view_or_cancel_order(self):
        order = self.place_order()
        other = self.new_client(customer=self.other_customer)
        self.assertEqual(other.get(f'/orders/{order}').status_code, 404)
        self.post(f'/orders/{order}/cancel', client=other)
        self.assertEqual(self.stock(), 10)
        self.assertNotIn(f'href="/orders/{order}"'.encode(), other.get('/orders').data)

    def test_admin_pipeline_and_shipped_delivered_cancellation_rejected(self):
        order = self.place_order()
        manager = self.new_client(employee=1)
        for status in ('PROCESSING', 'SHIPPED', 'DELIVERED'):
            self.post(f'/admin/orders/{order}/status', client=manager, status=status)
            self.assertEqual(self.scalar('SELECT order_status FROM customer_orders WHERE order_id=%s', (order,)), status)
            self.post(f'/orders/{order}/cancel')
            self.assertEqual(self.stock(), 10)
        self.assertEqual(self.scalar('SELECT delivery_status FROM deliveries WHERE order_id=%s', (order,)), 'DELIVERED')
        self.post(f'/admin/orders/{order}/status', client=manager, status='CANCELLED')
        self.assertEqual(self.stock(), 10)

    def test_customer_and_admin_concurrent_cancel_share_single_restore(self):
        order = self.place_order()
        manager = self.new_client(employee=1)
        barrier = Barrier(2)
        def customer_cancel():
            barrier.wait(timeout=10)
            return self.post(f'/orders/{order}/cancel', client=self.clone(self.client))
        def admin_cancel():
            barrier.wait(timeout=10)
            return self.post(f'/admin/orders/{order}/status', client=manager, status='CANCELLED')
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(customer_cancel), pool.submit(admin_cancel)
            self.assertEqual(first.result().status_code, 302)
            self.assertEqual(second.result().status_code, 302)
        self.assertEqual(self.stock(), 12)
        self.assertIn(f'/admin/orders/{order}'.encode(), manager.get('/admin/orders?status=CANCELLED').data)

    def test_manager_pages_and_customer_login(self):
        login = self.post('/login', account='employee', username='manager', password=self.password)
        self.assertEqual(login.status_code, 302)
        for path in ('/admin/', '/admin/orders', '/admin/products', '/admin/products/new', f'/admin/products/{self.part}/edit', '/admin/inventory', '/admin/contacts'):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.client.get('/admin/')
        self.post('/logout')
        self.client.get('/login')
        self.assertEqual(self.post('/login', account='customer', username='other', password=self.password).status_code, 302)
        with self.client.session_transaction() as session:
            self.assertEqual(session['customer_id'], self.other_customer)
        self.assertEqual(self.client.get('/admin/').status_code, 403)

    def test_staff_cannot_use_admin(self):
        staff = self.new_client(employee=self.staff)
        self.assertEqual(staff.get('/admin/').status_code, 403)
        self.assertEqual(self.post('/admin/inventory', client=staff).status_code, 403)

    def test_product_edit_does_not_change_ordered_price(self):
        order = self.place_order()
        manager = self.new_client(employee=1)
        response = self.post(f'/admin/products/{self.part}/edit', client=manager, supplier_id=1, part_name='Edited Test Part', part_number='EDIT-'+uuid4().hex, description='Synthetic', part_condition='REBUILT', price='99.95')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.scalar('SELECT price FROM parts WHERE part_id=%s', (self.part,)), Decimal('99.95'))
        self.assertIn(b'$25.00', self.client.get(f'/orders/{order}').data)

    def test_admin_inventory_save_and_stale_count_rejection(self):
        manager = self.new_client(employee=1)
        self.post('/admin/inventory', client=manager, store_id=1, part_id=self.part, quantity_on_hand=20, reorder_level=4, expected_quantity=12, expected_reorder=2)
        self.assertEqual(self.stock(), 20)
        self.post('/admin/inventory', client=manager, store_id=1, part_id=self.part, quantity_on_hand=100, reorder_level=4, expected_quantity=12, expected_reorder=2)
        self.assertEqual(self.stock(), 20)
        self.post('/admin/inventory', client=manager, store_id=1, part_id=self.part, quantity_on_hand=-1, reorder_level=4, expected_quantity=20, expected_reorder=4)
        self.assertEqual(self.stock(), 20)

    def test_csrf_and_invalid_order_requests_leave_data_unchanged(self):
        count = self.scalar('SELECT COUNT(*) FROM customer_orders')
        self.assertEqual(self.client.post('/checkout/place-order').status_code, 400)
        self.assertEqual(self.client.get('/orders/999999999/cancel').status_code, 405)
        self.assertEqual(self.client.get('/orders/999999999').status_code, 404)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customer_orders'), count)
        self.assertEqual(self.stock(), 12)

    def test_init_command_refuses_existing_schema(self):
        result = app.test_cli_runner().invoke(args=['init-empty-db'])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn('Refusing to initialize', result.output)
        self.assertEqual(self.stock(), 12)

    def test_catalog_search_stock_filters_and_sort(self):
        response = self.client.get('/catalog?search=Integration&sort=price_desc&condition=NEW&in_stock=1')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Integration Test Part', response.data)
        self.assertIn(b'in stock', response.data)
        self.assertNotIn(b'Integration Test Part', self.client.get('/catalog?search=nonexistent-unique-name').data)

    def test_competing_customers_cannot_oversell_last_units(self):
        with database(transaction=True) as (_, q):
            q.execute('UPDATE inventory SET quantity_on_hand=2 WHERE store_id=1 AND part_id=%s', (self.part,))
        other = self.new_client(customer=self.other_customer)
        first_token = self.prepare_checkout()
        second_token = self.prepare_checkout(client=other)
        barrier = Barrier(2)
        def buy(client, token):
            barrier.wait(timeout=10)
            return self.post('/checkout/place-order', client=client, checkout_token=token)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(buy, self.client, first_token), pool.submit(buy, other, second_token)]
            responses = [future.result() for future in futures]
        self.assertEqual(sum(r.location.endswith('/order-success') for r in responses), 1)
        self.assertEqual(self.stock(), 0)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM order_items WHERE part_id=%s', (self.part,)), 1)
