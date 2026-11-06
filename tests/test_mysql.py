"""Opt-in real-MySQL tests; run only through scripts/run_mysql_tests.py."""
import os
import re
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from werkzeug.security import generate_password_hash
os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app
from auth import _attempts
from db import database
from html_forms import FormPage, submit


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
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM payments WHERE order_id=%s', (ids[0],)), 1)
        self.assertEqual(self.scalar('SELECT amount FROM payments WHERE order_id=%s', (ids[0],)), Decimal('25.00'))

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

    def return_order(self, quantity=3, status='SHIPPED'):
        self.client = self.new_client(customer=1)
        order = self.place_order(items=[(self.part, quantity)])
        manager = self.new_client(employee=1)
        transitions = {'PLACED': (), 'PROCESSING': ('PROCESSING',),
                       'SHIPPED': ('PROCESSING', 'SHIPPED'),
                       'DELIVERED': ('PROCESSING', 'SHIPPED', 'DELIVERED'),
                       'CANCELLED': ('CANCELLED',)}
        for target in transitions[status]:
            self.post(f'/admin/orders/{order}/status', client=manager, status=target)
        self.assertEqual(self.scalar('SELECT order_status FROM customer_orders WHERE order_id=%s', (order,)), status)
        return order

    def latest_return(self, order, part=None):
        return self.scalar('SELECT COALESCE(MAX(return_id),0) FROM customer_returns WHERE order_id=%s AND part_id=%s',
                           (order, part or self.part))

    def request_item_return(self, order, quantity=1, version=None, client=None, part=None, reason='Part does not fit'):
        part = part or self.part
        if version is None:
            version = self.latest_return(order, part)
        return self.post(f'/orders/{order}/items/{part}/returns', client=client,
                         quantity=quantity, reason=reason, return_version=version)

    def review_item_return(self, return_id, decision='APPROVED', client=None):
        return self.post(f'/admin/returns/{return_id}/review', client=client or self.new_client(employee=1), decision=decision)

    def test_returns_request_approval_and_partial_return_limit(self):
        order = self.return_order()
        self.assertEqual(self.stock(), 9)
        self.assertIn(b'Manage item returns', self.client.get(f'/orders/{order}').data)
        form = self.client.get(f'/orders/{order}/returns')
        self.assertEqual(form.status_code, 200)
        self.assertIn(b'name="csrf_token"', form.data)
        self.assertIn(b'name="return_version" value="0"', form.data)
        self.assertIn(b'max="3"', form.data)
        self.request_item_return(order, quantity=2, reason='<script>unsafe()</script>')
        first = self.latest_return(order)
        self.assertGreater(first, 0)
        self.assertEqual(self.stock(), 9)
        history = self.client.get('/returns').data
        self.assertIn(f'Order #{order}'.encode(), history)
        self.assertIn(b'&lt;script&gt;unsafe()', history)
        self.assertNotIn(b'<script>unsafe()', history)
        manager = self.new_client(employee=1)
        self.assertIn(f'Return #{first}'.encode(), manager.get('/admin/returns').data)
        self.review_item_return(first, client=manager)
        self.assertEqual(self.stock(), 11)
        self.assertEqual(self.scalar('SELECT return_status FROM customer_returns WHERE return_id=%s', (first,)), 'APPROVED')
        self.assertIn(b'1 eligible', self.client.get(f'/orders/{order}/returns').data)
        self.request_item_return(order, quantity=1)
        second = self.latest_return(order)
        self.assertNotEqual(first, second)
        self.review_item_return(second)
        self.assertEqual(self.stock(), 12)
        self.request_item_return(order)
        self.assertEqual(self.latest_return(order), second)
        self.assertEqual(self.scalar('SELECT order_status FROM customer_orders WHERE order_id=%s', (order,)), 'SHIPPED')
        self.assertIn(b'$37.50', self.client.get(f'/orders/{order}').data)
        self.assertIn(f'Return #{first}'.encode(), manager.get('/admin/returns?status=APPROVED').data)

    def test_returns_rejection_frees_quantity_but_old_submission_stays_stale(self):
        order = self.return_order(status='DELIVERED')
        self.request_item_return(order, quantity=3, version=0)
        original = self.latest_return(order)
        self.review_item_return(original, decision='REJECTED')
        self.assertEqual(self.stock(), 9)
        self.request_item_return(order, quantity=3, version=0)
        self.assertEqual(self.latest_return(order), original)
        self.request_item_return(order, quantity=3)
        replacement = self.latest_return(order)
        self.assertNotEqual(replacement, original)
        self.review_item_return(replacement)
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT return_status FROM customer_returns WHERE return_id=%s', (original,)), 'REJECTED')

    def test_returns_concurrent_duplicate_requests_create_one_pending_record(self):
        order = self.return_order()
        responses = self.concurrent_posts(f'/orders/{order}/items/{self.part}/returns',
                                          [self.clone(self.client), self.clone(self.client)],
                                          quantity=1, reason='Does not fit', return_version=0)
        self.assertTrue(all(r.status_code == 302 for r in responses))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customer_returns WHERE order_id=%s', (order,)), 1)
        self.assertEqual(self.stock(), 9)
        self.request_item_return(order, quantity=1)  # A fresh version still cannot create two pending requests.
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customer_returns WHERE order_id=%s', (order,)), 1)

    def test_returns_concurrent_approvals_restore_stock_once(self):
        order = self.return_order()
        self.request_item_return(order, quantity=2)
        record = self.latest_return(order)
        responses = self.concurrent_posts(f'/admin/returns/{record}/review',
                                          [self.new_client(employee=1), self.new_client(employee=1)], decision='APPROVED')
        self.assertTrue(all(r.status_code == 302 for r in responses))
        self.assertEqual(self.stock(), 11)
        self.review_item_return(record)
        self.review_item_return(record, decision='REJECTED')
        self.assertEqual(self.stock(), 11)
        self.assertEqual(self.scalar('SELECT return_status FROM customer_returns WHERE return_id=%s', (record,)), 'APPROVED')
        self.request_item_return(order, quantity=1, version=0)
        self.assertEqual(self.latest_return(order), record)

    def test_returns_approval_and_rejection_race_have_one_final_decision(self):
        order = self.return_order()
        self.request_item_return(order, quantity=2)
        record = self.latest_return(order)
        barrier = Barrier(2)
        def decide(decision):
            client = self.new_client(employee=1)
            barrier.wait(timeout=10)
            return self.review_item_return(record, decision=decision, client=client)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(decide, ['APPROVED', 'REJECTED']))
        self.assertTrue(all(r.status_code == 302 for r in responses))
        status = self.scalar('SELECT return_status FROM customer_returns WHERE return_id=%s', (record,))
        self.assertIn(status, ('APPROVED', 'REJECTED'))
        self.assertEqual(self.stock(), 11 if status == 'APPROVED' else 9)

    def test_returns_legacy_accepted_quantities_block_excess_approval(self):
        for legacy_status in ('APPROVED', 'COMPLETED'):
            with self.subTest(status=legacy_status):
                self.part = self.new_part()
                order = self.return_order()
                with database(transaction=True) as (_, q):
                    q.execute('INSERT INTO customer_returns (order_id,part_id,quantity,return_status) VALUES (%s,%s,2,%s)', (order, self.part, legacy_status))
                    q.execute('UPDATE inventory SET quantity_on_hand=quantity_on_hand+2 WHERE store_id=1 AND part_id=%s', (self.part,))
                legacy = self.latest_return(order)
                self.request_item_return(order, quantity=2)
                self.assertEqual(self.latest_return(order), legacy)
                # A legacy pending request created outside the UI must be checked again at approval.
                with database(transaction=True) as (_, q):
                    q.execute("INSERT INTO customer_returns (order_id,part_id,quantity,return_status) VALUES (%s,%s,2,'REQUESTED')", (order, self.part))
                    excessive = q.lastrowid
                self.review_item_return(excessive)
                self.assertEqual(self.stock(), 11)
                self.assertEqual(self.scalar('SELECT return_status FROM customer_returns WHERE return_id=%s', (excessive,)), 'REQUESTED')
                self.review_item_return(excessive, decision='REJECTED')
                self.assertEqual(self.stock(), 11)

    def test_returns_missing_inventory_rolls_back_approval(self):
        part = self.new_part(stock=None)
        self.client = self.new_client(customer=1)
        with database(transaction=True) as (_, q):
            q.execute("INSERT INTO customer_orders (customer_id,store_id,order_status,shipping_address) VALUES (1,1,'SHIPPED','Synthetic missing-stock fixture')")
            order = q.lastrowid
            q.execute('INSERT INTO order_items (order_id,part_id,quantity,unit_price_at_order) VALUES (%s,%s,2,12.50)', (order, part))
        self.request_item_return(order, part=part)
        record = self.latest_return(order, part)
        self.review_item_return(record)
        self.assertEqual(self.scalar('SELECT return_status FROM customer_returns WHERE return_id=%s', (record,)), 'REQUESTED')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM inventory WHERE store_id=1 AND part_id=%s', (part,)), 0)

    def test_returns_restore_original_store_and_do_not_modify_payments(self):
        self.client = self.new_client(customer=1)
        with database(transaction=True) as (_, q):
            q.execute("INSERT INTO stores (store_name,street_address,city,state_code) VALUES ('Synthetic Returns Store','1 Example Street','Chicago','IL')")
            store = q.lastrowid
            q.execute('INSERT INTO inventory (store_id,part_id,quantity_on_hand,reorder_level) VALUES (%s,%s,8,2)', (store, self.part))
            q.execute("INSERT INTO customer_orders (customer_id,store_id,order_status,shipping_address) VALUES (1,%s,'DELIVERED','Synthetic return fixture')", (store,))
            order = q.lastrowid
            q.execute('INSERT INTO order_items (order_id,part_id,quantity,unit_price_at_order) VALUES (%s,%s,2,12.50)', (order, self.part))
            q.execute("INSERT INTO payments (order_id,payment_method,amount,payment_status) VALUES (%s,'SIMULATED_CARD',25,'SUCCESS')", (order,))
        self.request_item_return(order)
        self.review_item_return(self.latest_return(order))
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory WHERE store_id=%s AND part_id=%s', (store, self.part)), 9)
        self.assertEqual(self.scalar('SELECT payment_status FROM payments WHERE order_id=%s', (order,)), 'SUCCESS')
        self.assertEqual(self.scalar('SELECT amount FROM payments WHERE order_id=%s', (order,)), Decimal('25'))

    def test_returns_customer_ownership_authentication_and_csrf(self):
        order = self.return_order()
        self.request_item_return(order)
        record = self.latest_return(order)
        other = self.new_client(customer=self.other_customer)
        self.assertEqual(other.get(f'/orders/{order}/returns').status_code, 404)
        self.assertEqual(self.request_item_return(order, client=other).status_code, 404)
        self.assertNotIn(f'Order #{order}'.encode(), other.get('/returns').data)
        demo = self.new_client()
        self.assertIn('/login', demo.get('/returns').location)
        self.assertIn('/login', self.request_item_return(order, client=demo).location)
        self.assertEqual(self.review_item_return(record, client=self.client).status_code, 403)
        self.assertEqual(self.review_item_return(record, client=self.new_client(employee=self.staff)).status_code, 403)
        self.assertEqual(self.client.post(f'/orders/{order}/items/{self.part}/returns').status_code, 400)
        manager = self.new_client(employee=1)
        self.assertEqual(manager.post(f'/admin/returns/{record}/review').status_code, 400)
        self.assertEqual(self.stock(), 9)
        self.assertEqual(self.scalar('SELECT return_status FROM customer_returns WHERE return_id=%s', (record,)), 'REQUESTED')

    def test_returns_nonshipped_orders_and_unpurchased_parts_are_ineligible(self):
        for status in ('PLACED', 'PROCESSING', 'CANCELLED'):
            self.part = self.new_part()
            order = self.return_order(status=status)
            self.request_item_return(order)
            self.assertEqual(self.latest_return(order), 0)
        self.part = self.new_part()
        order = self.return_order()
        unpurchased = self.new_part()
        self.assertEqual(self.request_item_return(order, part=unpurchased).status_code, 404)
        self.assertEqual(self.latest_return(order, unpurchased), 0)

    def test_returns_pending_requests_are_per_item(self):
        self.client = self.new_client(customer=1)
        second = self.new_part()
        order = self.place_order(items=[(self.part, 2), (second, 2)])
        manager = self.new_client(employee=1)
        for status in ('PROCESSING', 'SHIPPED'):
            self.post(f'/admin/orders/{order}/status', client=manager, status=status)
        self.request_item_return(order, quantity=1)
        self.request_item_return(order, part=second, quantity=2)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customer_returns WHERE order_id=%s', (order,)), 2)
        self.review_item_return(self.latest_return(order))
        self.review_item_return(self.latest_return(order, second))
        self.assertEqual(self.stock(), 11)
        self.assertEqual(self.stock(second), 12)

    def test_returns_database_error_during_restock_preserves_pending_request(self):
        order = self.return_order()
        self.request_item_return(order)
        record = self.latest_return(order)
        with database(transaction=True) as (_, q):
            # An isolated synthetic overflow forces a real MySQL error and transaction rollback.
            q.execute('UPDATE inventory SET quantity_on_hand=2147483647 WHERE store_id=1 AND part_id=%s', (self.part,))
        response = self.review_item_return(record)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.stock(), 2147483647)
        self.assertEqual(self.scalar('SELECT return_status FROM customer_returns WHERE return_id=%s', (record,)), 'REQUESTED')

    def purchase_form(self, lines=None, supplier=1, store=1, manager=None):
        manager = manager or self.new_client(employee=1)
        response = manager.get(f'/admin/supplier-orders/new?supplier_id={supplier}&store_id={store}')
        self.assertEqual(response.status_code, 200)
        version = re.search(rb'name="creation_version" value="(\d+)"', response.data)
        self.assertIsNotNone(version)
        values = {'supplier_id': supplier, 'store_id': store, 'creation_version': version.group(1).decode(), 'part_id': []}
        for part, quantity, cost in (lines or [(self.part, 4, '7.25')]):
            values['part_id'].append(str(part))
            values[f'quantity_{part}'] = str(quantity)
            values[f'unit_cost_{part}'] = str(cost)
        return manager, values

    def purchase_order(self, lines=None, supplier=1, store=1, manager=None):
        manager, values = self.purchase_form(lines, supplier, store, manager)
        response = self.post('/admin/supplier-orders/new', client=manager, **values)
        self.assertEqual(response.status_code, 302)
        return int(response.location.rsplit('/', 1)[-1])

    def receive_purchase(self, order, manager=None):
        return self.post(f'/admin/supplier-orders/{order}/receive', client=manager or self.new_client(employee=1))

    def purchase_status(self, order):
        return self.scalar('SELECT order_status FROM supplier_orders WHERE supplier_order_id=%s', (order,))

    def test_purchasing_creation_details_receipt_and_replay(self):
        manager, values = self.purchase_form()
        values['placed_by_employee_id'] = self.staff
        response = self.post('/admin/supplier-orders/new', client=manager, **values)
        self.assertEqual(response.status_code, 302)
        order = int(response.location.rsplit('/', 1)[-1])
        self.assertEqual(self.purchase_status(order), 'PLACED')
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT placed_by_employee_id FROM supplier_orders WHERE supplier_order_id=%s', (order,)), 1)
        self.assertEqual(self.scalar('SELECT unit_cost FROM supplier_order_items WHERE supplier_order_id=%s', (order,)), Decimal('7.25'))
        details = manager.get(response.location)
        self.assertIn(b'$29.00', details.data)
        self.assertIn(b'Receive complete delivery', details.data)
        self.assertIn(b'name="csrf_token"', details.data)
        self.assertIn(f'PO #{order}'.encode(), manager.get('/admin/supplier-orders?status=PLACED').data)
        self.assertEqual(self.receive_purchase(order, manager).status_code, 302)
        self.assertEqual(self.stock(), 16)
        self.assertEqual(self.purchase_status(order), 'RECEIVED')
        self.assertNotIn(b'Receive complete delivery', manager.get(response.location).data)
        self.assertIn(f'PO #{order}'.encode(), manager.get('/admin/supplier-orders?status=RECEIVED').data)
        self.receive_purchase(order, manager)
        self.assertEqual(self.stock(), 16)
        before = self.scalar('SELECT COUNT(*) FROM supplier_orders')
        self.assertEqual(self.post('/admin/supplier-orders/new', client=manager, **values).status_code, 400)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM supplier_orders'), before)

    def payment_id(self, order):
        return self.scalar('SELECT MAX(payment_id) FROM payments WHERE order_id=%s', (order,))

    def payment_status(self, payment):
        return self.scalar('SELECT payment_status FROM payments WHERE payment_id=%s', (payment,))

    def review_payment(self, payment, target, expected='PENDING', client=None):
        return self.post(f'/admin/payments/{payment}/status', client=client or self.new_client(employee=1),
                         payment_status=target, expected_status=expected)

    def legacy_payment_order(self):
        with database(transaction=True) as (_, q):
            q.execute("INSERT INTO customer_orders (customer_id,store_id,shipping_address) VALUES (1,1,'Synthetic payment order')")
            order = q.lastrowid
            q.execute('INSERT INTO order_items (order_id,part_id,quantity,unit_price_at_order) VALUES (%s,%s,2,12.50)', (order, self.part))
        return order

    def test_payment_checkout_records_pending_saved_total_and_selected_method(self):
        self.client = self.new_client(customer=1)
        token = self.prepare_checkout()
        page = self.client.get('/checkout').data
        self.assertIn(b'name="payment_method"', page)
        self.assertNotIn(b'name="card_number"', page)
        self.post('/checkout/place-order', checkout_token=token, payment_method='CASH', amount='0.01',
                  transaction_reference='forged', payment_status='SUCCESS')
        with self.client.session_transaction() as session:
            order = session['last_order_id']
        with database() as (_, q):
            q.execute('SELECT * FROM payments WHERE order_id=%s', (order,))
            rows = q.fetchall()
        self.assertEqual(len(rows), 1)
        record = rows[0]
        self.assertEqual((record['payment_method'], record['payment_status'], record['amount']), ('CASH', 'PENDING', Decimal('25.00')))
        self.assertRegex(record['transaction_reference'], r'^DEMO-[a-f0-9]{32}$')
        self.assertIn(b'View your payment status', self.client.get('/order-success').data)
        self.assertEqual(self.stock(), 10)

    def test_payment_constraint_failure_rolls_back_entire_checkout(self):
        order = self.place_order()
        reference = self.scalar('SELECT transaction_reference FROM payments WHERE order_id=%s', (order,))
        token = self.prepare_checkout()
        before = {table: self.scalar(f'SELECT COUNT(*) FROM {table}') for table in ('customer_orders', 'order_items', 'payments')}
        with patch('payments.uuid4') as identifier:
            identifier.return_value.hex = reference.removeprefix('DEMO-')
            response = self.post('/checkout/place-order', checkout_token=token)
        self.assertTrue(response.location.endswith('/checkout'))
        for table, count in before.items():
            self.assertEqual(self.scalar(f'SELECT COUNT(*) FROM {table}'), count)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM checkout_requests WHERE token=%s', (token,)), 0)
        self.assertEqual(self.stock(), 10)
        with self.client.session_transaction() as session:
            self.assertTrue(session['cart'])
        self.assertTrue(self.post('/checkout/place-order', checkout_token=token).location.endswith('/order-success'))
        self.assertEqual(self.stock(), 8)

    def test_payment_invalid_checkout_method_and_excess_total_do_not_create_orders(self):
        token = self.prepare_checkout()
        count = self.scalar('SELECT COUNT(*) FROM customer_orders')
        self.post('/checkout/place-order', checkout_token=token, payment_method='WIRE')
        with database(transaction=True) as (_, q):
            q.execute('UPDATE parts SET price=99999999.99 WHERE part_id=%s', (self.part,))
        self.post('/checkout/place-order', checkout_token=token)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customer_orders'), count)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM checkout_requests WHERE token=%s', (token,)), 0)
        self.assertEqual(self.stock(), 12)

    def test_payment_customer_history_ownership_and_cancelled_audit(self):
        order = self.place_order()
        payment = self.payment_id(order)
        owner = self.new_client(customer=1)
        other = self.new_client(customer=self.other_customer)
        for path in ('/payments', f'/orders/{order}/payments'):
            self.assertIn('/login', self.client.get(path).location)
            self.assertEqual(self.new_client(employee=1).get(path).status_code, 403)
        self.assertEqual(other.get(f'/orders/{order}/payments').status_code, 404)
        self.assertNotIn(f'Payment #{payment}</strong>'.encode(), other.get('/payments').data)
        page = owner.get(f'/orders/{order}/payments')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'$25.00', page.data)
        self.assertNotIn(b'Mark success', page.data)
        self.post(f'/orders/{order}/cancel')
        self.assertEqual(self.payment_status(payment), 'FAILED')
        self.assertIn(f'Payment #{payment}</strong>'.encode(), owner.get('/payments').data)
        self.assertEqual(owner.get(f'/orders/{order}/payments').status_code, 200)

    def test_payment_manager_pages_status_filter_and_form_controls(self):
        order = self.place_order()
        payment = self.payment_id(order)
        manager = self.new_client(employee=1)
        self.assertIn(f'/admin/orders/{order}/payments'.encode(), manager.get(f'/admin/orders/{order}').data)
        page = manager.get(f'/admin/orders/{order}/payments')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'name="csrf_token"', page.data)
        self.assertIn(b'name="expected_status"', page.data)
        self.assertIn(b'Mark success', page.data)
        self.assertNotIn(b'Create pending attempt', page.data)
        self.review_payment(payment, 'FAILED')
        self.assertIn(b'Create pending attempt', manager.get(f'/admin/orders/{order}/payments').data)
        self.assertIn(f'Payment #{payment}</strong>'.encode(), manager.get('/admin/payments?status=FAILED').data)
        self.assertNotIn(f'Payment #{payment}</strong>'.encode(), manager.get('/admin/payments?status=SUCCESS').data)

    def test_payment_success_refund_terminal_states_preserve_order_and_stock(self):
        order = self.place_order()
        payment = self.payment_id(order)
        self.review_payment(payment, 'REFUNDED')
        self.assertEqual(self.payment_status(payment), 'PENDING')
        self.review_payment(payment, 'SUCCESS')
        self.review_payment(payment, 'FAILED')  # stale pending form
        self.assertEqual(self.payment_status(payment), 'SUCCESS')
        self.review_payment(payment, 'REFUNDED', 'SUCCESS')
        self.assertEqual(self.payment_status(payment), 'REFUNDED')
        for target in ('PENDING', 'SUCCESS', 'FAILED', 'REFUNDED'):
            self.review_payment(payment, target, 'REFUNDED')
        self.assertEqual(self.payment_status(payment), 'REFUNDED')
        self.assertEqual(self.stock(), 10)
        self.assertEqual(self.scalar('SELECT order_status FROM customer_orders WHERE order_id=%s', (order,)), 'PLACED')
        manager = self.new_client(employee=1)
        self.post(f'/admin/orders/{order}/payments/create', client=manager, payment_method='CASH', payment_version=payment)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM payments WHERE order_id=%s', (order,)), 1)
        self.assertNotIn(b'Create pending attempt', manager.get(f'/admin/orders/{order}/payments').data)

    def test_payment_retry_creation_concurrency_and_stale_form_replay(self):
        order = self.place_order()
        first = self.payment_id(order)
        self.review_payment(first, 'FAILED')
        responses = self.concurrent_posts(f'/admin/orders/{order}/payments/create',
            [self.new_client(employee=1), self.new_client(employee=1)], payment_method='CASH', payment_version=first)
        self.assertTrue(all(r.status_code == 302 for r in responses))
        second = self.payment_id(order)
        self.assertNotEqual(first, second)
        self.assertEqual(self.payment_status(first), 'FAILED')
        self.assertEqual(self.payment_status(second), 'PENDING')
        self.review_payment(second, 'FAILED')
        self.post(f'/admin/orders/{order}/payments/create', client=self.new_client(employee=1),
                  payment_method='CASH', payment_version=first)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM payments WHERE order_id=%s', (order,)), 2)
        self.assertEqual(self.stock(), 10)

    def test_payment_legacy_order_can_create_one_initial_attempt_without_backfill(self):
        order = self.legacy_payment_order()
        manager = self.new_client(employee=1)
        self.assertIn(b'No payment attempts recorded', manager.get(f'/admin/orders/{order}/payments').data)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM payments WHERE order_id=%s', (order,)), 0)
        responses = self.concurrent_posts(f'/admin/orders/{order}/payments/create',
            [manager, self.new_client(employee=1)], payment_method='SIMULATED_CARD', payment_version='0', amount='1.00')
        self.assertTrue(all(r.status_code == 302 for r in responses))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM payments WHERE order_id=%s', (order,)), 1)
        self.assertEqual(self.scalar('SELECT amount FROM payments WHERE order_id=%s', (order,)), Decimal('25.00'))
        self.assertEqual(self.stock(), 12)

    def test_payment_concurrent_success_and_failure_commit_one_decision(self):
        order = self.place_order()
        payment = self.payment_id(order)
        barrier = Barrier(2)
        def review(target):
            barrier.wait(timeout=10)
            return self.review_payment(payment, target)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(review, ('SUCCESS', 'FAILED')))
        self.assertTrue(all(r.status_code == 302 for r in responses))
        status = self.payment_status(payment)
        self.assertIn(status, ('SUCCESS', 'FAILED'))
        self.review_payment(payment, 'FAILED' if status == 'SUCCESS' else 'SUCCESS')
        self.assertEqual(self.payment_status(payment), status)
        self.assertEqual(self.stock(), 10)

    def test_payment_legacy_duplicate_attempts_cannot_both_succeed(self):
        order = self.place_order()
        first = self.payment_id(order)
        with database(transaction=True) as (_, q):
            q.execute("INSERT INTO payments (order_id,payment_method,amount) VALUES (%s,'CASH',25.00)", (order,))
            second = q.lastrowid
        barrier = Barrier(2)
        def review(payment):
            barrier.wait(timeout=10)
            return self.review_payment(payment, 'SUCCESS')
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(review, (first, second)))
        self.assertTrue(all(r.status_code == 302 for r in responses))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM payments WHERE order_id=%s AND payment_status='SUCCESS'", (order,)), 1)
        winner = first if self.payment_status(first) == 'SUCCESS' else second
        loser = second if winner == first else first
        self.review_payment(winner, 'REFUNDED', 'SUCCESS')
        self.review_payment(loser, 'SUCCESS')
        self.assertEqual(self.payment_status(loser), 'PENDING')
        self.review_payment(loser, 'FAILED')
        self.assertEqual(self.payment_status(loser), 'FAILED')

    def test_payment_success_uses_historical_prices_and_rejects_mismatched_legacy_amount(self):
        order = self.place_order()
        payment = self.payment_id(order)
        with database(transaction=True) as (_, q):
            q.execute('UPDATE parts SET price=99.99 WHERE part_id=%s', (self.part,))
            q.execute('UPDATE payments SET amount=24.99 WHERE payment_id=%s', (payment,))
        self.review_payment(payment, 'SUCCESS')
        self.assertEqual(self.payment_status(payment), 'PENDING')
        self.review_payment(payment, 'FAILED')
        self.post(f'/admin/orders/{order}/payments/create', client=self.new_client(employee=1),
                  payment_method='CASH', payment_version=payment)
        retry = self.payment_id(order)
        self.assertEqual(self.scalar('SELECT amount FROM payments WHERE payment_id=%s', (retry,)), Decimal('25.00'))
        self.review_payment(retry, 'SUCCESS')
        self.assertEqual(self.payment_status(retry), 'SUCCESS')

    def test_payment_cancellation_and_success_race_are_consistent(self):
        order = self.place_order()
        payment = self.payment_id(order)
        barrier = Barrier(2)
        def action(kind):
            barrier.wait(timeout=10)
            if kind == 'cancel':
                return self.post(f'/orders/{order}/cancel', client=self.new_client(customer=1))
            return self.review_payment(payment, 'SUCCESS')
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(action, ('cancel', 'pay')))
        self.assertTrue(all(r.status_code == 302 for r in responses))
        self.assertEqual(self.scalar('SELECT order_status FROM customer_orders WHERE order_id=%s', (order,)), 'CANCELLED')
        self.assertEqual(self.stock(), 12)
        status = self.payment_status(payment)
        self.assertIn(status, ('SUCCESS', 'FAILED'))
        self.review_payment(payment, 'SUCCESS')
        self.assertEqual(self.payment_status(payment), status)
        self.post(f'/admin/orders/{order}/payments/create', client=self.new_client(employee=1),
                  payment_method='CASH', payment_version=payment)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM payments WHERE order_id=%s', (order,)), 1)

    def test_payment_admin_cancellation_fails_pending_but_preserves_success(self):
        manager = self.new_client(employee=1)
        for successful in (False, True):
            order = self.place_order()
            payment = self.payment_id(order)
            if successful:
                self.review_payment(payment, 'SUCCESS')
            self.post(f'/admin/orders/{order}/status', client=manager, status='CANCELLED')
            self.assertEqual(self.payment_status(payment), 'SUCCESS' if successful else 'FAILED')
            if successful:
                self.review_payment(payment, 'REFUNDED', 'SUCCESS')
                self.assertEqual(self.payment_status(payment), 'REFUNDED')
            self.assertEqual(self.stock(), 12)

    def test_payment_authorization_csrf_unknown_records_and_post_only(self):
        order = self.place_order()
        payment = self.payment_id(order)
        manager = self.new_client(employee=1)
        for client in (self.new_client(customer=1), self.new_client(employee=self.staff)):
            for path in ('/admin/payments', f'/admin/orders/{order}/payments'):
                self.assertEqual(client.get(path).status_code, 403)
            self.assertEqual(self.review_payment(payment, 'SUCCESS', client=client).status_code, 403)
            self.assertEqual(self.post(f'/admin/orders/{order}/payments/create', client=client).status_code, 403)
        for path in (f'/admin/payments/{payment}/status', f'/admin/orders/{order}/payments/create'):
            self.assertEqual(manager.get(path).status_code, 405)
            self.assertEqual(manager.post(path).status_code, 400)
        self.assertIn('/login', self.review_payment(payment, 'SUCCESS', client=self.new_client()).location)
        self.assertEqual(manager.get('/admin/orders/2147483647/payments').status_code, 404)
        self.assertEqual(self.review_payment(2147483647, 'SUCCESS').status_code, 404)
        self.assertEqual(self.payment_status(payment), 'PENDING')

    def test_purchasing_concurrent_creation_form_creates_one_order(self):
        manager, values = self.purchase_form()
        before = self.scalar('SELECT COUNT(*) FROM supplier_orders')
        responses = self.concurrent_posts('/admin/supplier-orders/new', [self.clone(manager), self.clone(manager)], **values)
        self.assertEqual(sorted(r.status_code for r in responses), [302, 400])
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM supplier_orders'), before + 1)
        self.assertEqual(self.stock(), 12)

    def test_purchasing_concurrent_receipts_add_inventory_once(self):
        order = self.purchase_order()
        responses = self.concurrent_posts(f'/admin/supplier-orders/{order}/receive',
                                          [self.new_client(employee=1), self.new_client(employee=1)])
        self.assertTrue(all(r.status_code == 302 for r in responses))
        self.assertEqual(self.purchase_status(order), 'RECEIVED')
        self.assertEqual(self.stock(), 16)
        self.assertEqual(self.scalar('SELECT reorder_level FROM inventory WHERE store_id=1 AND part_id=%s', (self.part,)), 2)

    def test_purchasing_receipt_and_cancel_race_have_one_final_result(self):
        order = self.purchase_order()
        barrier = Barrier(2)
        def update(action):
            manager = self.new_client(employee=1)
            barrier.wait(timeout=10)
            return self.post(f'/admin/supplier-orders/{order}/{action}', client=manager)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(update, ['receive', 'cancel']))
        self.assertTrue(all(r.status_code == 302 for r in responses))
        status = self.purchase_status(order)
        self.assertIn(status, ('RECEIVED', 'CANCELLED'))
        self.assertEqual(self.stock(), 16 if status == 'RECEIVED' else 12)

    def test_purchasing_different_orders_receive_same_part_without_lost_stock(self):
        for initial in (12, None):
            self.part = self.new_part(stock=initial)
            first = self.purchase_order()
            second = self.purchase_order(lines=[(self.part, 5, '6.00')])
            barrier = Barrier(2)
            def receive(order):
                manager = self.new_client(employee=1)
                barrier.wait(timeout=10)
                return self.receive_purchase(order, manager)
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(receive, [first, second]))
            self.assertTrue(all(r.status_code == 302 for r in responses))
            self.assertEqual(self.stock(), (initial or 0) + 9)
            self.assertEqual(self.purchase_status(first), 'RECEIVED')
            self.assertEqual(self.purchase_status(second), 'RECEIVED')

    def test_purchasing_correct_store_and_new_inventory_default(self):
        with database(transaction=True) as (_, q):
            q.execute("INSERT INTO stores (store_name,street_address,city,state_code) VALUES ('Purchase Test Store','1 Synthetic Street','Chicago','IL')")
            store = q.lastrowid
        order = self.purchase_order(store=store)
        self.receive_purchase(order)
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory WHERE store_id=%s AND part_id=%s', (store, self.part)), 4)
        self.assertEqual(self.scalar('SELECT reorder_level FROM inventory WHERE store_id=%s AND part_id=%s', (store, self.part)), 5)
        self.assertEqual(self.scalar('SELECT store_id FROM supplier_orders WHERE supplier_order_id=%s', (order,)), store)

    def test_purchasing_multi_line_error_rolls_back_all_stock_and_allows_retry(self):
        first = self.new_part(stock=None)
        second = self.new_part(stock=2147483647)
        order = self.purchase_order(lines=[(first, 3, '5.25'), (second, 1, '10')])
        self.assertEqual(self.receive_purchase(order).status_code, 503)
        self.assertEqual(self.purchase_status(order), 'PLACED')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM inventory WHERE store_id=1 AND part_id=%s', (first,)), 0)
        self.assertEqual(self.stock(second), 2147483647)
        with database(transaction=True) as (_, q):
            q.execute('UPDATE inventory SET quantity_on_hand=0 WHERE store_id=1 AND part_id=%s', (second,))
        self.receive_purchase(order)
        self.assertEqual(self.stock(first), 3)
        self.assertEqual(self.stock(second), 1)
        self.assertEqual(self.purchase_status(order), 'RECEIVED')
        self.receive_purchase(order)
        self.assertEqual(self.stock(first), 3)
        self.assertEqual(self.stock(second), 1)

    def test_purchasing_wrong_supplier_and_unknown_store_leave_no_order(self):
        with database(transaction=True) as (_, q):
            q.execute("INSERT INTO suppliers (supplier_name) VALUES ('Different Test Supplier')")
            supplier = q.lastrowid
            q.execute("INSERT INTO parts (supplier_id,part_number,part_name,part_condition,price) VALUES (%s,%s,'Foreign Supplier Part','NEW',9.50)", (supplier, 'OTHER-'+uuid4().hex))
            foreign_part = q.lastrowid
        before = self.scalar('SELECT COUNT(*) FROM supplier_orders')
        manager, values = self.purchase_form(lines=[(self.part, 3, '5.00'), (foreign_part, 1, '6.00')])
        self.assertEqual(self.post('/admin/supplier-orders/new', client=manager, **values).status_code, 400)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM supplier_orders'), before)
        manager, values = self.purchase_form()
        values['store_id'] = 2147483647
        self.assertEqual(self.post('/admin/supplier-orders/new', client=manager, **values).status_code, 400)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM supplier_orders'), before)
        values['supplier_id'] = 2147483647
        self.assertEqual(self.post('/admin/supplier-orders/new', client=manager, **values).status_code, 400)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM supplier_orders'), before)

    def test_purchasing_cost_snapshot_survives_product_price_and_supplier_changes(self):
        order = self.purchase_order()
        with database(transaction=True) as (_, q):
            q.execute("INSERT INTO suppliers (supplier_name) VALUES ('New Product Supplier')")
            supplier = q.lastrowid
            q.execute('UPDATE parts SET price=99.95, supplier_id=%s WHERE part_id=%s', (supplier, self.part))
        manager = self.new_client(employee=1)
        self.assertIn(b'$29.00', manager.get(f'/admin/supplier-orders/{order}').data)
        self.receive_purchase(order, manager)
        self.assertEqual(self.stock(), 16)
        self.assertEqual(self.scalar('SELECT unit_cost FROM supplier_order_items WHERE supplier_order_id=%s', (order,)), Decimal('7.25'))

    def test_purchasing_cancel_keeps_audit_rows_and_prevents_receiving(self):
        order = self.purchase_order()
        manager = self.new_client(employee=1)
        self.post(f'/admin/supplier-orders/{order}/cancel', client=manager)
        self.assertEqual(self.purchase_status(order), 'CANCELLED')
        self.receive_purchase(order, manager)
        self.post(f'/admin/supplier-orders/{order}/cancel', client=manager)
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM supplier_order_items WHERE supplier_order_id=%s', (order,)), 1)
        self.assertIn(f'PO #{order}'.encode(), manager.get('/admin/supplier-orders?status=CANCELLED').data)

    def test_purchasing_authorization_csrf_and_post_only_actions(self):
        order = self.purchase_order()
        for client in (self.new_client(customer=1), self.new_client(employee=self.staff)):
            self.assertEqual(client.get('/admin/supplier-orders').status_code, 403)
            self.assertEqual(self.receive_purchase(order, client).status_code, 403)
        demo = self.new_client()
        self.assertIn('/login', demo.get('/admin/supplier-orders').location)
        self.assertIn('/login', self.receive_purchase(order, demo).location)
        manager = self.new_client(employee=1)
        self.assertEqual(manager.post(f'/admin/supplier-orders/{order}/receive').status_code, 400)
        self.assertEqual(manager.get(f'/admin/supplier-orders/{order}/receive').status_code, 405)
        self.assertEqual(manager.get(f'/admin/supplier-orders/{order}/cancel').status_code, 405)
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.purchase_status(order), 'PLACED')

    def test_purchasing_missing_order_empty_legacy_order_and_invalid_form(self):
        manager = self.new_client(employee=1)
        self.assertEqual(manager.get('/admin/supplier-orders/2147483647').status_code, 404)
        self.assertEqual(self.receive_purchase(2147483647, manager).status_code, 404)
        with database(transaction=True) as (_, q):
            q.execute('INSERT INTO supplier_orders (supplier_id,store_id) VALUES (1,1)')
            empty = q.lastrowid
        self.receive_purchase(empty, manager)
        self.assertEqual(self.purchase_status(empty), 'PLACED')
        self.assertNotIn(b'Receive complete delivery', manager.get(f'/admin/supplier-orders/{empty}').data)
        before = self.scalar('SELECT COUNT(*) FROM supplier_orders')
        manager, values = self.purchase_form(manager=manager)
        values[f'unit_cost_{self.part}'] = 'NaN'
        response = self.post('/admin/supplier-orders/new', client=manager, **values)
        self.assertEqual(response.status_code, 400)
        self.assertIn(b'supplier unit cost', response.data)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM supplier_orders'), before)

    def create_workflow_account(self, kind):
        username = 'workflow-' + uuid4().hex[:16]
        result = app.test_cli_runner().invoke(args=['create-account', '--account', kind, '--username', username,
            '--name', 'Synthetic Workflow Account', '--email', username + '@example.invalid', '--store-id', '1'],
            input=self.password + '\n' + self.password + '\n')
        self.assertEqual(result.exit_code, 0)
        self.assertIn('Account created.', result.output)
        self.assertNotIn(self.password, result.output)
        return username

    def sign_in_through_form(self, username, account='customer'):
        client = app.test_client()
        login = FormPage(client.get('/login')).form('/login')
        response = submit(client, login, username=username, password=self.password, account=account)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.request.path, '/admin/' if account == 'employee' else '/catalog')
        return client

    def test_end_to_end_accounts_shopping_fulfillment_returns_payments_and_cancellation(self):
        app.config['DEMO_MODE'] = False
        customer_name = self.create_workflow_account('customer')
        manager_name = self.create_workflow_account('manager')
        customer = self.sign_in_through_form(customer_name)
        manager = self.sign_in_through_form(manager_name, 'employee')
        customer_id = self.scalar('SELECT customer_id FROM customers WHERE username=%s', (customer_name,))
        self.assertNotEqual(customer_id, 1)
        for path in ('/admin/', '/admin/orders', '/admin/products', '/admin/inventory', '/admin/contacts',
                     '/admin/supplier-orders', '/admin/returns', '/admin/payments'):
            page = manager.get(path)
            self.assertEqual(page.status_code, 200, path)
            for form in FormPage(page).forms:
                if form.get('method', '').lower() == 'post':
                    self.assertTrue(form['data'].get('csrf_token'), path)

        # Existing stock input fields live outside their form and use HTML's form attribute.
        stock_form = FormPage(manager.get('/admin/inventory')).form(part_id=self.part, store_id=1)
        self.assertEqual(stock_form['data']['quantity_on_hand'], '12')
        self.assertEqual(submit(manager, stock_form, quantity_on_hand=14).status_code, 200)
        self.assertEqual(self.stock(), 14)
        submit(manager, stock_form, quantity_on_hand=500)  # old count must not overwrite the new stock
        self.assertEqual(self.stock(), 14)

        # Select the GET supplier form by its method, independent of navigation/logout forms.
        choose = next(form for form in FormPage(manager.get('/admin/supplier-orders/new')).forms
                      if form.get('method') == 'get')
        parts_page = submit(manager, choose, supplier_id=1, store_id=1)
        purchase = FormPage(parts_page).form('/admin/supplier-orders/new', method='post', supplier_id=1)
        delivery_page = submit(manager, purchase, part_id=[str(self.part)],
                               **{f'quantity_{self.part}': '4', f'unit_cost_{self.part}': '7.25'})
        self.assertEqual(delivery_page.status_code, 200)
        po_id = int(delivery_page.request.path.rsplit('/', 1)[-1])
        receipt = FormPage(delivery_page).form(f'/admin/supplier-orders/{po_id}/receive')
        self.assertIn('data-confirm', receipt)
        self.assertEqual(submit(manager, receipt).status_code, 200)
        self.assertEqual(self.stock(), 18)
        submit(manager, receipt)
        self.assertEqual(self.stock(), 18)

        number = self.scalar('SELECT part_number FROM parts WHERE part_id=%s', (self.part,))
        catalog = FormPage(customer.get('/catalog')).form('/catalog')
        search = submit(customer, catalog, search=number, in_stock='1', sort='price_asc')
        add = FormPage(search).form(f'/cart/add/{self.part}')
        cart = submit(customer, add)
        for _ in range(2):
            cart = submit(customer, FormPage(cart).form(f'/cart/update/{self.part}/increase'))
        cart = submit(customer, FormPage(cart).form(f'/cart/update/{self.part}/decrease'))
        cart = submit(customer, FormPage(cart).form(f'/cart/remove/{self.part}'))
        self.assertIn(b'Your cart is empty', cart.data)
        cart = submit(customer, add)
        for _ in range(2):
            cart = submit(customer, FormPage(cart).form(f'/cart/update/{self.part}/increase'))
        address = FormPage(customer.get('/checkout')).form('/checkout')
        review = submit(customer, address, shipping_address='456 Synthetic Road, Chicago, IL 60601')
        place = FormPage(review).form('/checkout/place-order')
        confirmation = submit(customer, place, payment_method='CASH')
        self.assertEqual(confirmation.status_code, 200)
        self.assertIn(b'$37.50', confirmation.data)
        order = self.scalar('SELECT MAX(order_id) FROM customer_orders WHERE customer_id=%s', (customer_id,))
        self.assertEqual(self.stock(), 15)
        submit(customer, place, payment_method='CASH')
        self.assertEqual(self.stock(), 15)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customer_orders WHERE customer_id=%s', (customer_id,)), 1)
        self.assertIn(f'/orders/{order}', FormPage(customer.get('/orders')).links)
        self.assertIn(f'/orders/{order}/payments', FormPage(customer.get(f'/orders/{order}')).links)

        other = self.sign_in_through_form(self.create_workflow_account('customer'))
        for suffix in ('', '/returns', '/payments'):
            self.assertEqual(other.get(f'/orders/{order}{suffix}').status_code, 404)
        self.assertEqual(other.get('/admin/').status_code, 403)
        for status in ('PROCESSING', 'SHIPPED', 'DELIVERED'):
            form = FormPage(manager.get(f'/admin/orders/{order}')).form(f'/admin/orders/{order}/status')
            self.assertEqual(submit(manager, form, status=status).status_code, 200)
        self.assertEqual(self.scalar('SELECT delivery_status FROM deliveries WHERE order_id=%s', (order,)), 'DELIVERED')
        self.assertNotIn(f'/orders/{order}/cancel', [f['action'] for f in FormPage(customer.get(f'/orders/{order}')).forms])

        request_form = FormPage(customer.get(f'/orders/{order}/returns')).form(f'/orders/{order}/items/{self.part}/returns')
        self.assertEqual(submit(customer, request_form, quantity=1, reason='Synthetic fitment check').status_code, 200)
        submit(customer, request_form, quantity=1, reason='Duplicate submission')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customer_returns WHERE order_id=%s', (order,)), 1)
        return_id = self.scalar('SELECT return_id FROM customer_returns WHERE order_id=%s', (order,))
        approve = FormPage(manager.get('/admin/returns')).form(f'/admin/returns/{return_id}/review', decision='APPROVED')
        self.assertEqual(submit(manager, approve).status_code, 200)
        submit(manager, approve)
        self.assertEqual(self.stock(), 16)
        self.assertIn(b'Approved', customer.get('/returns').data)

        payment = self.payment_id(order)
        failure = FormPage(manager.get(f'/admin/orders/{order}/payments')).form(f'/admin/payments/{payment}/status', payment_status='FAILED')
        self.assertEqual(submit(manager, failure).status_code, 200)
        attempt = FormPage(manager.get(f'/admin/orders/{order}/payments')).form(f'/admin/orders/{order}/payments/create')
        self.assertEqual(submit(manager, attempt, payment_method='CASH').status_code, 200)
        submit(manager, attempt)
        payment = self.payment_id(order)
        success = FormPage(manager.get(f'/admin/orders/{order}/payments')).form(f'/admin/payments/{payment}/status', payment_status='SUCCESS')
        self.assertEqual(submit(manager, success).status_code, 200)
        self.assertEqual(self.payment_status(payment), 'SUCCESS')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM payments WHERE order_id=%s', (order,)), 2)
        self.assertIn(b'Success', customer.get('/payments').data)
        self.assertIn(b'$37.50', customer.get(f'/orders/{order}/payments').data)
        self.assertEqual(self.stock(), 16)

        # A separate placed order exercises customer cancellation and retained payment audit.
        cart = submit(customer, add)
        address = FormPage(customer.get('/checkout')).form('/checkout')
        review = submit(customer, address, shipping_address='456 Synthetic Road, Chicago, IL 60601')
        submit(customer, FormPage(review).form('/checkout/place-order'))
        cancelled = self.scalar('SELECT MAX(order_id) FROM customer_orders WHERE customer_id=%s', (customer_id,))
        cancel = FormPage(customer.get(f'/orders/{cancelled}')).form(f'/orders/{cancelled}/cancel')
        self.assertIn('data-confirm', cancel)
        self.assertEqual(submit(customer, cancel).status_code, 200)
        submit(customer, cancel)
        self.assertEqual(self.stock(), 16)
        self.assertNotIn(f'/orders/{cancelled}', FormPage(customer.get('/orders')).links)
        self.assertEqual(self.payment_status(self.payment_id(cancelled)), 'FAILED')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM order_items WHERE order_id=%s', (cancelled,)), 1)

        logout = FormPage(customer.get('/payments')).form('/logout')
        self.assertEqual(submit(customer, logout).status_code, 200)
        for path in ('/cart', '/orders', '/returns', '/payments'):
            self.assertIn('/login', customer.get(path).location)

    def test_checkout_price_change_rolls_back_and_requires_fresh_review(self):
        token = self.prepare_checkout()
        counts = {table: self.scalar(f'SELECT COUNT(*) FROM {table}') for table in ('customer_orders', 'order_items', 'payments')}
        with database(transaction=True) as (_, q):
            q.execute('UPDATE parts SET price=14.75 WHERE part_id=%s', (self.part,))
        response = self.post('/checkout/place-order', checkout_token=token)
        self.assertTrue(response.location.endswith('/checkout'))
        for table, count in counts.items():
            self.assertEqual(self.scalar(f'SELECT COUNT(*) FROM {table}'), count)
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM checkout_requests WHERE token=%s', (token,)), 0)
        review = self.client.get('/checkout')
        self.assertIn(b'$29.50', review.data)
        fresh = FormPage(review).form('/checkout/place-order')
        self.assertNotEqual(fresh['data']['checkout_token'], token)
        self.post('/checkout/place-order', checkout_token=token)
        self.assertEqual(self.stock(), 12)
        self.assertEqual(submit(self.client, fresh).status_code, 200)
        with self.client.session_transaction() as session:
            order = session['last_order_id']
        self.assertEqual(self.scalar('SELECT amount FROM payments WHERE order_id=%s', (order,)), Decimal('29.50'))
        self.assertEqual(self.stock(), 10)

    def test_invalid_address_form_cannot_reuse_previous_checkout_token(self):
        token = self.prepare_checkout()
        form = FormPage(self.client.get('/checkout')).form('/checkout')
        response = submit(self.client, form, shipping_address='short')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(FormPage(response).form('/checkout')['data']['shipping_address'], 'short')
        self.assertNotIn('/checkout/place-order', [form['action'] for form in FormPage(response).forms])
        self.post('/checkout/place-order', checkout_token=token)
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM checkout_requests WHERE token=%s', (token,)), 0)

    def test_all_post_routes_reject_missing_and_wrong_csrf(self):
        for client in (self.new_client(customer=1), self.new_client(employee=1)):
            for rule in app.url_map.iter_rules():
                if 'POST' not in rule.methods:
                    continue
                path = re.sub(r'<[^>]+>', lambda match: 'increase' if match.group() == '<action>' else '1', rule.rule)
                for data in ({}, {'csrf_token': 'not-the-session-token'}):
                    response = client.post(path, data=data)
                    self.assertEqual(response.status_code, 400, path)
        self.assertEqual(self.stock(), 12)

    def test_revoked_manager_session_loses_all_admin_access(self):
        username = self.create_workflow_account('manager')
        manager = self.sign_in_through_form(username, 'employee')
        with database(transaction=True) as (_, q):
            q.execute("UPDATE employees SET employee_role='Staff' WHERE username=%s", (username,))
        for rule in app.url_map.iter_rules():
            if not rule.rule.startswith('/admin'):
                continue
            path = re.sub(r'<[^>]+>', '1', rule.rule)
            if 'GET' in rule.methods:
                self.assertEqual(manager.get(path).status_code, 403, path)
            if 'POST' in rule.methods:
                self.assertEqual(self.post(path, client=manager).status_code, 403, path)
        self.assertEqual(self.stock(), 12)

    def test_local_account_creation_rejects_duplicates_and_invalid_input(self):
        username = self.create_workflow_account('customer')
        before = self.scalar('SELECT COUNT(*) FROM customers')
        result = app.test_cli_runner().invoke(args=['create-account', '--account', 'customer', '--username', username,
            '--name', 'Duplicate', '--email', 'duplicate-' + uuid4().hex + '@example.invalid'],
            input=self.password + '\n' + self.password + '\n')
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn('Account not created', result.output)
        self.assertNotIn(self.password, result.output)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customers'), before)
        self.sign_in_through_form(username)  # duplicate attempt did not replace the original credentials
        result = app.test_cli_runner().invoke(args=['create-account', '--account', 'customer', '--username', 'invalid',
            '--name', 'Invalid', '--email', 'missing-at-sign'], input=self.password + '\n' + self.password + '\n')
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customers'), before)

    def test_customer_registration_profile_default_address_and_duplicate_signup(self):
        username = 'signup-' + uuid4().hex[:16]
        browser = app.test_client()
        form = FormPage(browser.get('/register')).form('/register')
        details = dict(full_name='Registered Customer', email=username+'@example.invalid', phone='555-0123',
                       address='123 Profile Street, Chicago, IL 60601', username=username,
                       password=self.password, confirm_password=self.password, employee_role='Manager')
        before = self.scalar('SELECT COUNT(*) FROM employees')
        response = submit(browser, form, **details)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.request.path, '/login')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM employees'), before)
        self.assertEqual(submit(browser, form, **details).status_code, 400)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM customers WHERE username=%s', (username,)), 1)
        customer = self.sign_in_through_form(username)
        self.post(f'/cart/add/{self.part}', client=customer)
        checkout = customer.get('/checkout')
        self.assertIn(b'123 Profile Street', checkout.data)
        self.assertEqual(submit(customer, FormPage(checkout).form('/checkout/place-order')).status_code, 200)
        with customer.session_transaction() as session:
            order, identity = session['last_order_id'], session['customer_id']
        old_hash = self.scalar('SELECT password_hash FROM customers WHERE customer_id=%s', (identity,))
        profile = FormPage(customer.get('/account')).form('/account')
        response = submit(customer, profile, full_name='Updated Customer', address='789 Future Street, Chicago, IL 60601', customer_id=self.other_customer)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.scalar('SELECT full_name FROM customers WHERE customer_id=%s', (identity,)), 'Updated Customer')
        self.assertEqual(self.scalar('SELECT password_hash FROM customers WHERE customer_id=%s', (identity,)), old_hash)
        self.assertEqual(self.scalar('SELECT shipping_address FROM customer_orders WHERE order_id=%s', (order,)), details['address'])
        self.assertEqual(self.scalar('SELECT full_name FROM customers WHERE customer_id=%s', (self.other_customer,)), 'Other Test Customer')
        self.post(f'/cart/add/{self.part}', client=customer)
        self.assertIn(b'789 Future Street', customer.get('/checkout').data)

    def test_customer_store_selection_checkout_and_cancellation_use_selected_inventory(self):
        with database(transaction=True) as (_, q):
            q.execute("INSERT INTO stores (store_name,street_address,city,state_code) VALUES ('Second Customer Store','2 Synthetic St','Dallas','TX')")
            store = q.lastrowid
            q.execute('INSERT INTO inventory (store_id,part_id,quantity_on_hand) VALUES (%s,%s,8)', (store, self.part))
        token = self.prepare_checkout()
        choose = FormPage(self.client.get('/stores')).form('/stores', store_id=store)
        response = submit(self.client, choose)
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as session:
            self.assertNotIn('cart', session)
            self.assertNotIn('checkout_token', session)
        order = self.place_order()
        self.assertEqual(self.scalar('SELECT store_id FROM customer_orders WHERE order_id=%s', (order,)), store)
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory WHERE store_id=%s AND part_id=%s', (store,self.part)), 6)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM checkout_requests WHERE token=%s', (token,)), 0)
        self.post('/stores', store_id='1')
        self.post(f'/orders/{order}/cancel')
        self.assertEqual(self.stock(), 12)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory WHERE store_id=%s AND part_id=%s', (store,self.part)), 8)

    def test_customer_profile_duplicate_email_rolls_back(self):
        customer = self.new_client(customer=self.other_customer)
        profile = FormPage(customer.get('/account')).form('/account')
        response = submit(customer, profile, full_name='Must not persist', email='demo@example.invalid',
                          address='456 Synthetic Street, Chicago, IL 60601')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.scalar('SELECT full_name FROM customers WHERE customer_id=%s', (self.other_customer,)), 'Other Test Customer')

    def test_manager_employee_crud_staff_login_and_deactivation_preserve_history(self):
        manager = self.new_client(employee=1)
        username = 'web-staff-' + uuid4().hex[:12]
        create = FormPage(manager.get('/admin/employees/new')).form('/admin/employees/new')
        values = dict(full_name='Web Staff',email=username+'@example.invalid',username=username,store_id=1,
                      employee_role='Staff',password=self.password,confirm_password=self.password)
        response = submit(manager, create, **values)
        self.assertEqual(response.status_code, 200)
        employee = self.scalar('SELECT employee_id FROM employees WHERE username=%s', (username,))
        old_hash = self.scalar('SELECT password_hash FROM employees WHERE employee_id=%s', (employee,))
        self.assertEqual(submit(manager, create, **values).status_code, 400)
        staff = app.test_client()
        response = submit(staff, FormPage(staff.get('/login')).form('/login'), account='employee', username=username, password=self.password)
        self.assertEqual(response.request.path, '/store')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(staff.get('/admin/').status_code, 403)
        edit = FormPage(manager.get(f'/admin/employees/{employee}/edit')).form(f'/admin/employees/{employee}/edit')
        self.assertEqual(submit(manager, edit, full_name='Renamed Staff').status_code, 200)
        self.assertEqual(self.scalar('SELECT password_hash FROM employees WHERE employee_id=%s', (employee,)), old_hash)
        with database(transaction=True) as (_,q):
            q.execute('INSERT INTO supplier_orders (supplier_id,store_id,placed_by_employee_id) VALUES (1,1,%s)', (employee,))
            purchase = q.lastrowid
        deactivate = FormPage(manager.get('/admin/employees')).form(f'/admin/employees/{employee}/deactivate')
        self.assertEqual(submit(manager, deactivate).status_code, 200)
        self.assertEqual(staff.get('/store').status_code, 403)
        self.assertEqual(self.scalar('SELECT employee_role FROM employees WHERE employee_id=%s', (employee,)), 'Inactive')
        self.assertEqual(self.scalar('SELECT placed_by_employee_id FROM supplier_orders WHERE supplier_order_id=%s', (purchase,)), employee)
        self.assertEqual(self.scalar('SELECT password_hash FROM employees WHERE employee_id=%s', (employee,)), old_hash)
        self.assertEqual(submit(manager, edit, employee_role='Manager').status_code, 400)
        self.assertEqual(self.scalar('SELECT employee_role FROM employees WHERE employee_id=%s', (employee,)), 'Inactive')
        inactive_login = app.test_client()
        response = submit(inactive_login, FormPage(inactive_login.get('/login')).form('/login'), account='employee', username=username, password=self.password)
        self.assertEqual(response.status_code, 401)
        reactivate = FormPage(manager.get(f'/admin/employees/{employee}/edit')).form(f'/admin/employees/{employee}/edit')
        self.assertEqual(submit(manager, reactivate, employee_role='Staff').status_code, 200)
        response = submit(inactive_login, FormPage(inactive_login.get('/login')).form('/login'), account='employee', username=username, password=self.password)
        self.assertEqual(response.request.path, '/store')

    def test_manager_cannot_deactivate_or_demote_self(self):
        manager = self.new_client(employee=1)
        response = self.post('/admin/employees/1/deactivate',client=manager,expected_role='Manager',expected_store='1')
        self.assertEqual(response.status_code,302)
        edit=FormPage(manager.get('/admin/employees/1/edit')).form('/admin/employees/1/edit')
        self.assertEqual(submit(manager,edit,employee_role='Staff').status_code,400)
        self.assertEqual(self.scalar('SELECT employee_role FROM employees WHERE employee_id=1'),'Manager')

    def test_manager_store_creation_replay_edit_and_customer_visibility(self):
        manager=self.new_client(employee=1)
        form=FormPage(manager.get('/admin/stores/new')).form('/admin/stores/new')
        unique='Expansion '+uuid4().hex[:12]
        fields=dict(store_name=unique,street_address='100 Expansion Way',city='Austin',state_code='tx',phone='555-0199')
        responses=self.concurrent_posts('/admin/stores/new',[manager,self.new_client(employee=1)],**{**dict(form['data']),**fields})
        self.assertEqual(sorted(r.status_code for r in responses),[302,400])
        store=self.scalar('SELECT store_id FROM stores WHERE store_name=%s',(unique,))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM stores WHERE store_name=%s',(unique,)),1)
        self.assertEqual(self.scalar('SELECT state_code FROM stores WHERE store_id=%s',(store,)),'TX')
        self.assertIn(unique.encode(),self.client.get('/stores').data)
        self.assertIn(unique.encode(),manager.get('/admin/inventory').data)
        edit=FormPage(manager.get(f'/admin/stores/{store}/edit')).form(f'/admin/stores/{store}/edit')
        self.assertEqual(submit(manager,edit,city='Houston').status_code,200)
        self.assertEqual(self.scalar('SELECT city FROM stores WHERE store_id=%s',(store,)),'Houston')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM inventory WHERE store_id=%s',(store,)),0)

    def test_staff_dashboard_follows_database_store_assignment(self):
        username=self.create_workflow_account('manager')
        employee=self.scalar('SELECT employee_id FROM employees WHERE username=%s',(username,))
        with database(transaction=True) as (_,q):
            q.execute("INSERT INTO stores (store_name,street_address,city,state_code) VALUES ('Isolated staff store','1 Staff Way','Austin','TX')")
            store=q.lastrowid
            q.execute("UPDATE employees SET store_id=%s,employee_role='Staff' WHERE employee_id=%s",(store,employee))
        staff=self.new_client(employee=employee)
        page=staff.get('/store?store_id=1')
        self.assertEqual(page.status_code,200)
        self.assertIn(b'Isolated staff store',page.data)
        self.assertNotIn(b'Integration Test Part',page.data)
        self.assertEqual(staff.get('/admin/employees').status_code,403)

    def test_reports_date_boundaries_store_scope_saved_prices_and_no_join_fanout(self):
        manager=self.new_client(employee=1)
        with database(transaction=True) as (_,q):
            q.execute("INSERT INTO stores (store_name,street_address,city,state_code) VALUES ('Report Store','1 Report Way','Austin','TX')")
            store=q.lastrowid
            q.execute('INSERT INTO inventory (store_id,part_id,quantity_on_hand,reorder_level) VALUES (%s,%s,3,5)',(store,self.part))
            for placed,quantity,status in [('2024-02-01 00:00:00',1,'PLACED'),('2024-02-29 00:00:00',2,'PLACED'),
                                           ('2024-02-29 23:59:59',3,'PLACED'),('2024-03-01 00:00:00',7,'PLACED'),
                                           ('2024-01-31 23:59:59',8,'PLACED'),('2024-02-29 12:00:00',4,'CANCELLED')]:
                q.execute('INSERT INTO customer_orders (customer_id,store_id,order_date,order_status,shipping_address) VALUES (1,%s,%s,%s,%s)',(store,placed,status,'1 Report Way'))
                order=q.lastrowid
                q.execute('INSERT INTO order_items VALUES (%s,%s,%s,12.50)',(order,self.part,quantity))
                # Legacy multiple attempts must not multiply any report count/value.
                for _ in range(2):
                    q.execute("INSERT INTO payments (order_id,payment_method,amount,payment_status) VALUES (%s,'CASH',12.50,'FAILED')",(order,))
            q.execute('UPDATE parts SET price=99 WHERE part_id=%s',(self.part,))
            q.execute("INSERT INTO customer_orders (customer_id,store_id,order_date,shipping_address) VALUES (1,1,'2024-02-29 10:00:00','Other store')")
            q.execute('INSERT INTO order_items VALUES (%s,%s,9,12.50)',(q.lastrowid,self.part))
        for period,units,value in [('day',5,'62.50'),('month',6,'75.00')]:
            page=manager.get(f'/admin/reports?period={period}&date=2024-02-29&store_id={store}')
            self.assertEqual(page.status_code,200)
            match=re.search(fr'<tr data-part="{self.part}" data-store="{store}">(.*?)</tr>',page.text,re.S)
            self.assertIsNotNone(match)
            self.assertIn(f'data-units>{units}</td>',match[1])
            self.assertIn(f'data-value>${value}</td>',match[1])
            self.assertIn('Reorder',match[1])
            self.assertNotIn('data-store="1"',page.text)
            cancelled=re.search(r'<tr data-order-status="CANCELLED">(.*?)</tr>',page.text,re.S)[1]
            self.assertIn('data-count>1</td>',cancelled)
            self.assertIn('data-value>$50.00</td>',cancelled)
        self.assertEqual(self.scalar('SELECT quantity_on_hand FROM inventory WHERE store_id=%s AND part_id=%s',(store,self.part)),3)
        self.assertEqual(manager.get('/admin/reports?store_id=2147483647').status_code,404)
        self.assertEqual(manager.get('/admin/reports?store_id=abc').status_code,400)
        self.assertEqual(manager.get('/admin/reports?date=2026-W45-5').status_code,400)

    def test_employee_report_preserves_inactive_roster_and_period_purchase_activity(self):
        username=self.create_workflow_account('manager')
        employee=self.scalar('SELECT employee_id FROM employees WHERE username=%s',(username,))
        with database(transaction=True) as (_,q):
            q.execute("UPDATE employees SET employee_role='Inactive' WHERE employee_id=%s",(employee,))
            for placed,status in [('2024-02-29 12:00:00','PLACED'),('2024-02-29 12:00:00','RECEIVED'),
                                 ('2024-02-29 12:00:00','CANCELLED'),('2024-03-01 00:00:00','PLACED')]:
                q.execute('INSERT INTO supplier_orders (supplier_id,store_id,placed_by_employee_id,order_date,order_status) VALUES (1,2,%s,%s,%s)',(employee,placed,status))
        manager=self.new_client(employee=1)
        page=manager.get('/admin/reports?period=month&date=2024-02-29&store_id=1')
        self.assertEqual(page.status_code,200)
        row=re.search(fr'<tr data-employee="{employee}">(.*?)</tr>',page.text,re.S)[1]
        self.assertIn('Inactive',row)
        self.assertIn('data-orders>3</td><td>1</td><td>1</td>',row)
        self.assertNotIn('password_hash',page.text)
        empty=manager.get('/admin/reports?period=day&date=1001-01-01')
        self.assertEqual(empty.status_code,200)
        self.assertIn(b'No orders were placed',empty.data)

    def test_delivery_plan_fulfillment_customer_visibility_and_terminal_records(self):
        from datetime import timedelta
        order=self.place_order()
        manager=self.new_client(employee=1)
        path=f'/admin/orders/{order}/delivery'
        expected=str(self.scalar('SELECT CURRENT_DATE')+timedelta(days=3))
        tracking='TRACK-'+uuid4().hex
        form=FormPage(manager.get(path)).form(path)
        response=submit(manager,form,expected_delivery_date=expected,tracking_number=tracking)
        self.assertEqual(response.status_code,200)
        self.assertIn(tracking.encode(),response.data)
        self.assertEqual(submit(manager,form,expected_delivery_date=expected,tracking_number=tracking).status_code,400)
        self.assertEqual(self.stock(),10)
        self.assertEqual(self.scalar('SELECT delivery_status FROM deliveries WHERE order_id=%s',(order,)),'PENDING')
        customer=self.new_client(customer=1)
        self.assertIn(tracking.encode(),customer.get(f'/orders/{order}/delivery').data)
        self.assertEqual(self.new_client(customer=self.other_customer).get(f'/orders/{order}/delivery').status_code,404)
        self.assertEqual(self.new_client(employee=self.staff).get(f'/orders/{order}/delivery').status_code,403)
        stale=FormPage(manager.get(path)).form(path)
        for status in ['PROCESSING','SHIPPED','DELIVERED']:
            self.assertEqual(self.post(f'/admin/orders/{order}/status',client=manager,status=status).status_code,302)
            self.assertEqual(self.stock(),10)
        self.assertEqual(self.scalar('SELECT delivery_status FROM deliveries WHERE order_id=%s',(order,)),'DELIVERED')
        self.assertIsNotNone(self.scalar('SELECT shipped_date FROM deliveries WHERE order_id=%s',(order,)))
        self.assertIsNotNone(self.scalar('SELECT delivered_date FROM deliveries WHERE order_id=%s',(order,)))
        self.assertEqual(str(self.scalar('SELECT expected_delivery_date FROM deliveries WHERE order_id=%s',(order,))),expected)
        self.assertEqual(submit(manager,stale,tracking_number='CHANGED').status_code,400)
        self.assertEqual(self.scalar('SELECT tracking_number FROM deliveries WHERE order_id=%s',(order,)),tracking)
        self.assertNotIn(b'Save delivery details',manager.get(path).data)

    def test_delivery_validation_unique_tracking_and_stale_edits_rollback(self):
        first=self.place_order()
        second=self.place_order()
        manager=self.new_client(employee=1)
        path=f'/admin/orders/{first}/delivery'
        form=FormPage(manager.get(path)).form(path)
        for updates in [dict(expected_delivery_date='2026-02-30'),dict(expected_delivery_date='2026-W45-5'),dict(expected_delivery_date='1000-01-01'),dict(tracking_number='x'*101)]:
            self.assertEqual(submit(manager,form,**updates).status_code,400)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM deliveries WHERE order_id=%s',(first,)),0)
        tracking='UNIQUE-'+uuid4().hex
        self.assertEqual(submit(manager,form,tracking_number=tracking).status_code,200)
        second_path=f'/admin/orders/{second}/delivery'
        duplicate=FormPage(manager.get(second_path)).form(second_path)
        self.assertEqual(submit(manager,duplicate,tracking_number=tracking).status_code,400)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM deliveries WHERE order_id=%s',(second,)),0)
        edit=FormPage(manager.get(path)).form(path)
        self.assertEqual(submit(manager,edit,tracking_number=tracking+'A').status_code,200)
        self.assertEqual(submit(manager,edit,tracking_number=tracking+'B').status_code,400)
        self.assertEqual(self.scalar('SELECT tracking_number FROM deliveries WHERE order_id=%s',(first,)),tracking+'A')
        self.assertEqual(self.stock(),8)

    def test_simultaneous_delivery_creation_has_one_record(self):
        order=self.place_order()
        manager=self.new_client(employee=1)
        path=f'/admin/orders/{order}/delivery'
        data=dict(FormPage(manager.get(path)).form(path)['data'])
        data['tracking_number']='CONCURRENT-'+uuid4().hex
        responses=self.concurrent_posts(path,[manager,self.new_client(employee=1)],**data)
        self.assertEqual(sorted(r.status_code for r in responses),[302,400])
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM deliveries WHERE order_id=%s',(order,)),1)
        self.assertEqual(self.stock(),10)

    def test_delivery_scheduling_cancel_race_cannot_revive_order_or_change_stock_twice(self):
        order=self.place_order()
        manager=self.new_client(employee=1)
        path=f'/admin/orders/{order}/delivery'
        data=dict(FormPage(manager.get(path)).form(path)['data'])
        barrier=Barrier(2)
        def schedule():
            barrier.wait(timeout=10)
            return self.post(path,client=manager,**data)
        def cancel():
            barrier.wait(timeout=10)
            return self.post(f'/orders/{order}/cancel')
        with ThreadPoolExecutor(max_workers=2) as pool:
            scheduled,cancelled=pool.submit(schedule),pool.submit(cancel)
            self.assertIn(scheduled.result().status_code,[302,400])
            self.assertEqual(cancelled.result().status_code,302)
        self.assertEqual(self.scalar('SELECT order_status FROM customer_orders WHERE order_id=%s',(order,)),'CANCELLED')
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM deliveries WHERE order_id=%s AND delivery_status <> 'CANCELLED'",(order,)),0)
        self.assertEqual(self.stock(),12)
        self.assertEqual(self.post(path,client=manager,**data).status_code,400)
        self.assertEqual(self.stock(),12)

    def test_delivery_list_includes_cancellations_and_only_latest_payment_attempt(self):
        order=self.place_order()
        self.post(f'/orders/{order}/cancel')
        with database(transaction=True) as (_,q):
            q.execute("INSERT INTO payments (order_id,payment_method,amount,payment_status) VALUES (%s,'CASH',25,'FAILED')",(order,))
        manager=self.new_client(employee=1)
        page=manager.get('/admin/deliveries?status=CANCELLED')
        self.assertEqual(page.status_code,200)
        self.assertEqual(page.text.count(f'data-order="{order}"'),1)
        row=re.search(fr'<tr data-order="{order}">(.*?)</tr>',page.text,re.S)[1]
        self.assertIn('Cash',row)
        self.assertIn('Failed',row)
        self.assertIn('Cancelled',row)
        self.assertEqual(manager.get('/admin/deliveries?status=INVALID').status_code,400)
        self.assertEqual(manager.get('/admin/orders/2147483647/delivery').status_code,404)
