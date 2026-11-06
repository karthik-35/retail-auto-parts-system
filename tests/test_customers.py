import os
import unittest
from unittest.mock import MagicMock, patch
from werkzeug.security import check_password_hash

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app


class CustomerTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, DEMO_MODE=True, STORE_ID=1)
        self.client = app.test_client()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.mock = patch('mysql.connector.connect', return_value=self.connection)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        with self.client.session_transaction() as session:
            session['csrf_token'] = 'token'

    def details(self):
        return dict(csrf_token='token', full_name='Test Customer', email='new@example.invalid', phone='555-0100',
                    address='123 Test Street, Chicago, IL 60601', username='new-customer',
                    password='test-only-password-123', confirm_password='test-only-password-123')

    def test_registration_hashes_password_and_ignores_role_or_customer_id(self):
        values = self.details()
        response = self.client.post('/register', data={**values, 'employee_role': 'Manager', 'customer_id': '99'})
        self.assertTrue(response.location.endswith('/login'))
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('INSERT INTO customers', sql)
        self.assertNotIn('employee', sql)
        self.assertTrue(check_password_hash(params[-1], values['password']))
        self.assertNotEqual(params[-1], values['password'])
        self.connection.commit.assert_called_once()

    def test_invalid_registration_does_not_write_or_echo_password(self):
        for key, value in [('email', 'invalid'), ('full_name', ''), ('address', 'short'),
                           ('username', 'bad space'), ('phone', '1' * 21), ('confirm_password', 'different')]:
            response = self.client.post('/register', data={**self.details(), key: value})
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(b'test-only-password-123', response.data)
        self.connection.commit.assert_not_called()

    def test_account_requires_login_even_in_demo_and_rejects_employees(self):
        self.assertIn('/login', self.client.get('/account').location)
        with self.client.session_transaction() as session:
            session['employee_id'] = 1
        self.assertEqual(self.client.get('/account').status_code, 403)
        self.connection.cursor.assert_not_called()

    def test_profile_write_uses_session_identity_and_preserves_password(self):
        with self.client.session_transaction() as session:
            session['customer_id'] = 7
        self.cursor.fetchone.return_value = {'customer_id': 7}
        response = self.client.post('/account', data={**self.details(), 'customer_id': '99'})
        self.assertTrue(response.location.endswith('/account'))
        sql, params = self.cursor.execute.call_args.args
        self.assertEqual(params[-1], 7)
        self.assertNotIn('password_hash', sql)
        self.assertNotIn('customer_orders', sql)

    def test_store_switch_clears_cart_and_quote_but_not_order_history(self):
        with self.client.session_transaction() as session:
            session.update(cart={'1': 2}, checkout_token='old', checkout_prices={'1': '5.00'}, last_order_id=9)
        self.cursor.fetchone.return_value = {'store_id': 2}
        self.client.post('/stores', data={'csrf_token': 'token', 'store_id': '2'})
        with self.client.session_transaction() as session:
            self.assertEqual(session['selected_store_id'], 2)
            for key in ('cart', 'checkout_token', 'checkout_prices'):
                self.assertNotIn(key, session)
            self.assertEqual(session['last_order_id'], 9)
        self.connection.commit.assert_not_called()

    def test_invalid_or_missing_store_does_not_change_session(self):
        for value in ('-1', '0', 'no', '１', '2147483648'):
            self.assertEqual(self.client.post('/stores', data={'csrf_token': 'token', 'store_id': value}).status_code, 400)
        self.cursor.fetchone.return_value = None
        self.assertEqual(self.client.post('/stores', data={'csrf_token': 'token', 'store_id': '7'}).status_code, 404)
        with self.client.session_transaction() as session:
            self.assertNotIn('selected_store_id', session)

    def test_all_customer_forms_require_csrf(self):
        for path in ('/register', '/account', '/stores'):
            self.assertEqual(self.client.post(path).status_code, 400)
        self.connection.cursor.assert_not_called()
