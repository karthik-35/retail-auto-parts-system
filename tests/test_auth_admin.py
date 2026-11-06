import os
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch
from werkzeug.security import generate_password_hash

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app
from auth import _attempts, password_matches
from orders import transition_order


class AuthAdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hash = generate_password_hash('test-only-password-123')

    def setUp(self):
        _attempts.clear()
        app.config.update(TESTING=True, DEMO_MODE=True)
        self.client = app.test_client()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.cursor.rowcount = 1
        self.connect = patch('mysql.connector.connect', return_value=self.connection)
        self.connect.start()
        self.addCleanup(self.connect.stop)
        self.addCleanup(app.config.update, DEMO_MODE=True)
        with self.client.session_transaction() as session:
            session['csrf_token'] = 'token'

    def post(self, path, **data):
        return self.client.post(path, data={'csrf_token': 'token', **data})

    def manager_session(self):
        with self.client.session_transaction() as session:
            session['employee_id'] = 1
        self.cursor.fetchone.return_value = {'employee_id': 1, 'employee_role': 'Manager', 'full_name': 'Test Manager', 'store_id': 1}

    def test_every_admin_route_requires_authentication(self):
        for rule in app.url_map.iter_rules():
            if rule.rule.startswith('/admin'):
                path = rule.rule.replace('<int:order_id>', '1').replace('<int:part_id>', '1').replace('<int:return_id>', '1').replace('<int:payment_id>', '1')
                if 'GET' in rule.methods:
                    self.assertEqual(self.client.get(path).status_code, 302, path)
                if 'POST' in rule.methods:
                    self.assertEqual(self.post(path).status_code, 302, path)
        self.connection.cursor.assert_not_called()

    def test_customer_cannot_access_admin(self):
        with self.client.session_transaction() as session:
            session['customer_id'] = 2
        self.assertEqual(self.client.get('/admin/').status_code, 403)
        self.assertEqual(self.post('/admin/orders/7/status', status='CANCELLED').status_code, 403)
        self.connection.commit.assert_not_called()

    def test_staff_or_revoked_manager_cannot_write(self):
        self.manager_session()
        for record in (None, {'employee_role': 'Staff'}):
            self.cursor.fetchone.return_value = record
            self.assertEqual(self.post('/admin/orders/7/status', status='CANCELLED').status_code, 403)
        self.connection.commit.assert_not_called()

    def test_admin_csrf_is_required(self):
        self.manager_session()
        self.assertEqual(self.client.post('/admin/inventory').status_code, 400)
        self.connection.commit.assert_not_called()

    def test_disabling_demo_requires_login_for_customer_actions(self):
        app.config['DEMO_MODE'] = False
        for path in ('/cart', '/checkout', '/orders', '/orders/1'):
            self.assertEqual(self.client.get(path).status_code, 302)
        self.assertEqual(self.post('/checkout/place-order').status_code, 302)
        self.connection.commit.assert_not_called()

    def test_customer_login_rotates_session_and_uses_database_identity(self):
        self.cursor.fetchone.return_value = {'customer_id': 9, 'full_name': 'Test Customer', 'password_hash': self.hash}
        with self.client.session_transaction() as session:
            session['cart'] = {'1': 2}
        response = self.post('/login', username='test', password='test-only-password-123', account='customer')
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertEqual(session['customer_id'], 9)
            self.assertNotIn('cart', session)
            self.assertNotIn('csrf_token', session)

    def test_manager_login(self):
        self.cursor.fetchone.return_value = {'employee_id': 8, 'full_name': 'Test Manager', 'password_hash': self.hash, 'employee_role': 'Manager'}
        response = self.post('/login', username='test', password='test-only-password-123', account='employee')
        self.assertTrue(response.location.endswith('/admin/'))

    def test_placeholder_password_is_never_plaintext(self):
        self.assertFalse(password_matches('password', 'password'))
        self.assertFalse(password_matches('scrypt:invalid', 'password'))

    def test_bad_login_has_generic_error(self):
        self.cursor.fetchone.return_value = None
        response = self.post('/login', username='unknown', password='wrong')
        self.assertEqual(response.status_code, 401)
        self.assertIn(b'Unable to sign in', response.data)

    def test_login_throttle(self):
        from time import monotonic
        _attempts['127.0.0.1'] = [monotonic()] * 10
        response = self.post('/login', username='unknown', password='wrong')
        self.assertEqual(response.status_code, 429)
        self.connection.cursor.assert_not_called()

    def test_logout_clears_identity_and_cart(self):
        with self.client.session_transaction() as session:
            session.update(customer_id=2, cart={'1': 2})
        self.post('/logout')
        with self.client.session_transaction() as session:
            self.assertNotIn('customer_id', session)
            self.assertNotIn('cart', session)

    def test_logged_in_customer_history_is_not_demo_history(self):
        with self.client.session_transaction() as session:
            session['customer_id'] = 9
        self.cursor.fetchall.return_value = []
        self.client.get('/orders')
        self.assertEqual(self.cursor.execute.call_args.args[1], (9,))

    def test_inventory_concurrent_update_is_rejected(self):
        self.manager_session()
        self.cursor.fetchone.side_effect = [self.cursor.fetchone.return_value, {'quantity_on_hand': 5, 'reorder_level': 2}]
        self.post('/admin/inventory', store_id='1', part_id='2', quantity_on_hand='20', reorder_level='2', expected_quantity='6', expected_reorder='2')
        self.connection.commit.assert_not_called()
        self.assertFalse(any('UPDATE inventory' in c.args[0] for c in self.cursor.execute.call_args_list))

    def test_invalid_product_prices_are_rejected(self):
        self.manager_session()
        self.cursor.fetchall.return_value = []
        for price in ('NaN', 'Infinity', '-1', '1.001', '100000000', 'bad'):
            response = self.post('/admin/products/new', part_name='Test', part_number='TEST', description='', part_condition='NEW', supplier_id='1', price=price)
            self.assertEqual(response.status_code, 400, price)
        self.connection.commit.assert_not_called()

    def test_invalid_status_transitions_are_rejected(self):
        for before, after in [('PLACED', 'DELIVERED'), ('SHIPPED', 'CANCELLED'), ('DELIVERED', 'PLACED'), ('CANCELLED', 'PLACED')]:
            with self.assertRaises(ValueError):
                transition_order(self.cursor, {'order_id': 1, 'store_id': 1, 'order_status': before}, after)
        self.cursor.execute.assert_not_called()

    def test_shipped_delivery_blocks_cancellation_even_if_order_is_placed(self):
        self.cursor.fetchone.return_value = {'delivery_status': 'SHIPPED'}
        with self.assertRaises(ValueError):
            transition_order(self.cursor, {'order_id': 1, 'store_id': 1, 'order_status': 'PLACED'}, 'CANCELLED')
        self.assertFalse(any('UPDATE inventory' in c.args[0] for c in self.cursor.execute.call_args_list))
