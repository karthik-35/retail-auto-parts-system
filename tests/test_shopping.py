import os
import unittest
import mysql.connector
from decimal import Decimal
from unittest.mock import MagicMock, patch

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app


class ShoppingTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, DEMO_MODE=True, STORE_ID=1)
        self.client = app.test_client()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.cursor.rowcount = 1
        self.connect = patch('mysql.connector.connect', return_value=self.connection)
        self.connect.start()
        self.addCleanup(self.connect.stop)
        with self.client.session_transaction() as session:
            session['csrf_token'] = 'token'

    def post(self, path, **data):
        return self.client.post(path, data={'csrf_token': 'token', **data})

    def checkout_session(self):
        with self.client.session_transaction() as session:
            session.update(cart={'2': 2}, shipping_address='123 Test Street, Chicago, IL 60601',
                           checkout_token='a' * 64, checkout_prices={'2': '12.50'})

    def test_home_and_empty_cart_render(self):
        for path in ('/', '/cart'):
            self.assertEqual(self.client.get(path).status_code, 200)
        self.connection.cursor.assert_not_called()

    def test_search_and_filter_values_are_bound(self):
        self.cursor.fetchall.return_value = []
        response = self.client.get('/catalog?search=%27%20OR%201=1&sort=price_desc&condition=REBUILT&in_stock=1')
        self.assertEqual(response.status_code, 200)
        sql, params = self.cursor.execute.call_args.args
        self.assertNotIn("' OR 1=1", sql)
        self.assertIn('p.price DESC', sql)
        self.assertEqual(params, (1, "%' OR 1=1%", "%' OR 1=1%", 'REBUILT', 'REBUILT', 1))

    def test_sort_injection_falls_back_to_name(self):
        self.cursor.fetchall.return_value = []
        self.client.get('/catalog?sort=DROP%20TABLE%20parts')
        self.assertNotIn('DROP', self.cursor.execute.call_args.args[0])

    def test_add_missing_or_out_of_stock_part_does_not_change_cart(self):
        for stock in (None, {'quantity_on_hand': 0}):
            self.cursor.fetchone.return_value = stock
            self.post('/cart/add/2')
            with self.client.session_transaction() as session:
                self.assertFalse(session.get('cart'))

    def test_add_increase_decrease_and_remove(self):
        self.cursor.fetchone.return_value = {'quantity_on_hand': 10}
        self.post('/cart/add/2')
        self.post('/cart/update/2/increase')
        with self.client.session_transaction() as session:
            self.assertEqual(session['cart'], {'2': 2})
        self.post('/cart/update/2/decrease')
        self.post('/cart/update/2/decrease')
        with self.client.session_transaction() as session:
            self.assertEqual(session['cart'], {})
        self.post('/cart/add/2')
        self.post('/cart/remove/2')
        with self.client.session_transaction() as session:
            self.assertEqual(session['cart'], {})

    def test_invalid_cart_is_rejected_without_database_write(self):
        for quantity in (-1, 0, 11, True, '2'):
            with self.client.session_transaction() as session:
                session['cart'] = {'2': quantity}
            self.assertEqual(self.post('/checkout/place-order').status_code, 400)
        self.connection.commit.assert_not_called()

    def test_cart_changes_invalidate_checkout_token(self):
        self.checkout_session()
        self.post('/cart/remove/2')
        with self.client.session_transaction() as session:
            self.assertNotIn('checkout_token', session)

    def test_empty_checkout_does_not_create_order(self):
        self.assertEqual(self.post('/checkout/place-order').status_code, 302)
        self.connection.commit.assert_not_called()

    def test_missing_checkout_token_does_not_create_order(self):
        self.checkout_session()
        self.post('/checkout/place-order')
        self.connection.commit.assert_not_called()

    def test_checkout_locks_stock_saves_price_and_deducts(self):
        self.checkout_session()
        self.cursor.fetchone.side_effect = [
            {'customer_id': 1, 'order_id': None},
            {'part_id': 2, 'part_name': 'Brake pad', 'price': Decimal('12.50'), 'quantity_on_hand': 9},
        ]
        self.cursor.lastrowid = 15
        response = self.post('/checkout/place-order', checkout_token='a' * 64)
        self.assertTrue(response.location.endswith('/order-success'))
        self.connection.commit.assert_called_once()
        calls = self.cursor.execute.call_args_list
        self.assertTrue(any('FOR UPDATE' in c.args[0] and 'inventory' in c.args[0] for c in calls))
        line = next(c for c in calls if 'INSERT INTO order_items' in c.args[0])
        self.assertEqual(line.args[1], (15, 2, 2, Decimal('12.50')))
        with self.client.session_transaction() as session:
            self.assertNotIn('cart', session)
            self.assertEqual(session['last_order_id'], 15)

    def test_duplicate_checkout_uses_existing_order(self):
        self.checkout_session()
        self.cursor.fetchone.return_value = {'customer_id': 1, 'order_id': 15}
        self.post('/checkout/place-order', checkout_token='a' * 64)
        self.assertFalse(any('INSERT INTO customer_orders' in c.args[0] or 'UPDATE inventory' in c.args[0] for c in self.cursor.execute.call_args_list))
        with self.client.session_transaction() as session:
            self.assertEqual(session['last_order_id'], 15)

    def test_insufficient_stock_rolls_back_and_keeps_cart(self):
        self.checkout_session()
        self.cursor.fetchone.side_effect = [{'customer_id': 1, 'order_id': None}, {'part_id': 2, 'part_name': 'Brake pad', 'price': Decimal('12.50'), 'quantity_on_hand': 1}]
        self.post('/checkout/place-order', checkout_token='a' * 64)
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()
        with self.client.session_transaction() as session:
            self.assertEqual(session['cart'], {'2': 2})

    def test_order_details_are_scoped_and_use_order_prices(self):
        self.cursor.fetchone.return_value = {'order_id': 15, 'order_date': '2026-11-05', 'order_status': 'PLACED', 'shipping_address': '123 Test Street'}
        self.cursor.fetchall.return_value = [{'part_name': 'Test brake', 'part_number': 'TB-2', 'quantity': 3, 'unit_price_at_order': Decimal('12.50'), 'subtotal': Decimal('37.50')}]
        response = self.client.get('/orders/15')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'$37.50', response.data)
        self.assertIn(b'TB-2', response.data)
        first = self.cursor.execute.call_args_list[0]
        self.assertIn('customer_id = %s', first.args[0])
        self.assertEqual(first.args[1], (15, 1))

    def test_missing_or_foreign_order_details_return_404(self):
        self.cursor.fetchone.return_value = None
        self.assertEqual(self.client.get('/orders/999').status_code, 404)

    def test_all_post_routes_reject_missing_csrf(self):
        for path in ('/cart/add/1', '/cart/remove/1', '/cart/update/1/increase', '/cart/clear', '/checkout', '/checkout/place-order'):
            self.assertEqual(self.client.post(path).status_code, 400, path)

    def test_database_error_page_does_not_leak_exception(self):
        with patch('mysql.connector.connect', side_effect=mysql.connector.Error('SENSITIVE-CONNECTION-DETAILS')):
            response = self.client.get('/catalog')
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b'SENSITIVE-CONNECTION-DETAILS', response.data)
        self.assertNotIn(b'Traceback', response.data)

    def test_read_failures_log_codes_without_database_values(self):
        for path, status in (('/parts', 500), ('/orders', 503), ('/catalog', 503)):
            with self.subTest(path=path), self.assertLogs(app.logger, level='ERROR') as logs:
                with patch('mysql.connector.connect', side_effect=mysql.connector.Error('PRIVATE-DATABASE-VALUE', errno=1045)):
                    response = self.client.get(path)
            self.assertEqual(response.status_code, status)
            self.assertNotIn(b'PRIVATE-DATABASE-VALUE', response.data)
            self.assertNotIn('PRIVATE-DATABASE-VALUE', '\n'.join(logs.output))
            self.assertIn('1045', '\n'.join(logs.output))

    def test_mutation_failures_log_codes_and_still_roll_back(self):
        for path in ('/checkout/place-order', '/orders/7/cancel'):
            self.checkout_session()
            self.connection.reset_mock()
            self.cursor.execute.side_effect = mysql.connector.Error('PRIVATE-DATABASE-VALUE', errno=1062)
            with self.subTest(path=path), self.assertLogs(app.logger, level='WARNING') as logs:
                response = self.post(path, checkout_token='a' * 64)
            self.assertEqual(response.status_code, 302)
            self.assertNotIn('PRIVATE-DATABASE-VALUE', '\n'.join(logs.output))
            self.assertIn('1062', '\n'.join(logs.output))
            self.connection.rollback.assert_called_once()
            self.connection.commit.assert_not_called()

    def test_price_change_after_review_requires_new_confirmation(self):
        self.checkout_session()
        self.cursor.lastrowid = 15
        self.cursor.fetchone.return_value = {'part_id': 2, 'part_name': 'Brake pad', 'part_number': 'BP',
                                            'price': Decimal('12.50'), 'quantity_on_hand': 9}
        self.assertEqual(self.client.get('/checkout').status_code, 200)
        with self.client.session_transaction() as session:
            token = session['checkout_token']
        self.cursor.execute.reset_mock()
        self.cursor.fetchone.side_effect = [
            {'customer_id': 1, 'order_id': None},
            {'part_id': 2, 'part_name': 'Brake pad', 'price': Decimal('19.99'), 'quantity_on_hand': 9},
        ]
        response = self.post('/checkout/place-order', checkout_token=token)
        self.assertTrue(response.location.endswith('/checkout'))
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()
        self.assertFalse(any('INSERT INTO customer_orders' in c.args[0] for c in self.cursor.execute.call_args_list))

    def test_invalid_address_preserves_draft_and_blocks_old_saved_address(self):
        self.checkout_session()
        self.cursor.fetchone.return_value = {'part_id': 2, 'part_name': 'Brake pad', 'part_number': 'BP',
                                            'price': Decimal('12.50'), 'quantity_on_hand': 9}
        response = self.post('/checkout', shipping_address='short')
        self.assertEqual(response.status_code, 400)
        self.assertIn(b'>short</textarea>', response.data)
        self.assertNotIn(b'action="/checkout/place-order"', response.data)
        with self.client.session_transaction() as session:
            self.assertNotIn('checkout_token', session)

    def test_checkout_shows_stock_shortage_and_cart_recovery_link(self):
        self.checkout_session()
        self.cursor.fetchone.return_value = {'part_id': 2, 'part_name': 'Brake pad', 'part_number': 'BP',
                                            'price': Decimal('12.50'), 'quantity_on_hand': 1}
        response = self.client.get('/checkout')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Only 1 available', response.data)
        self.assertNotIn(b'action="/checkout/place-order"', response.data)
