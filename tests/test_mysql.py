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
