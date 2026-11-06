import os
import unittest
from unittest.mock import MagicMock, patch
from werkzeug.exceptions import Forbidden
from werkzeug.security import generate_password_hash

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app
from auth import _attempts
from management import check_role_change, lock_personnel


class ManagementTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, DEMO_MODE=True)
        _attempts.clear()
        self.client = app.test_client()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.mock = patch('mysql.connector.connect', return_value=self.connection)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        with self.client.session_transaction() as session:
            session.update(employee_id=1, csrf_token='token')

    def test_staff_login_uses_store_mode_and_inactive_login_is_rejected(self):
        password = 'synthetic-management-password'
        record = dict(employee_id=8, employee_role='Staff', full_name='Test Staff', password_hash=generate_password_hash(password))
        self.cursor.fetchone.return_value = record
        response = self.client.post('/login', data=dict(csrf_token='token', account='employee', username='staff', password=password))
        self.assertTrue(response.location.endswith('/store'))
        with self.client.session_transaction() as session:
            session['csrf_token'] = 'token'
        self.cursor.fetchone.return_value = {**record, 'employee_role': 'Inactive'}
        self.assertEqual(self.client.post('/login', data=dict(csrf_token='token', account='employee', username='staff', password=password)).status_code, 401)

    def test_staff_store_mode_queries_only_assigned_store(self):
        self.cursor.fetchone.side_effect = [dict(employee_id=1, employee_role='Staff', full_name='Test Staff', store_id=7),
                                          dict(store_name='Assigned Store', street_address='Test street', city='Test City', state_code='TX')]
        self.cursor.fetchall.return_value = []
        response = self.client.get('/store?store_id=99')
        self.assertEqual(response.status_code, 200)
        for call in self.cursor.execute.call_args_list[1:]:
            self.assertEqual(call.args[1], (7,))
        self.assertNotIn(b'Manager dashboard', response.data)

    def test_inactive_session_cannot_access_store_mode(self):
        self.cursor.fetchone.return_value = dict(employee_role='Inactive')
        self.assertEqual(self.client.get('/store').status_code, 403)

    def test_role_change_rechecks_actor_inside_lock(self):
        with app.test_request_context():
            from flask import session
            session['employee_id'] = 1
            self.cursor.fetchall.return_value = [dict(employee_id=1, employee_role='Staff', store_id=1)]
            with self.assertRaises(Forbidden):
                lock_personnel(self.cursor)
            self.assertIn('FOR UPDATE', self.cursor.execute.call_args.args[0])

    def test_manager_cannot_remove_own_access(self):
        with app.test_request_context():
            from flask import session
            session['employee_id'] = 1
            employee = dict(employee_id=1, employee_role='Manager')
            with self.assertRaises(ValueError):
                check_role_change([employee], employee, 'Inactive')

    def test_last_manager_cannot_be_removed(self):
        with app.test_request_context():
            from flask import session
            session['employee_id'] = 2
            employee = dict(employee_id=1, employee_role='Manager')
            with self.assertRaises(ValueError):
                check_role_change([employee], employee, 'Staff')

    def test_staff_cannot_manage_employees_or_stores(self):
        self.cursor.fetchone.return_value = dict(employee_role='Staff')
        for path in ('/admin/employees', '/admin/employees/new', '/admin/stores', '/admin/stores/new'):
            self.assertEqual(self.client.get(path).status_code, 403)
        for path in ('/admin/employees/new', '/admin/employees/1/deactivate', '/admin/stores/new'):
            self.assertEqual(self.client.post(path, data={'csrf_token':'token'}).status_code, 403)
        self.connection.commit.assert_not_called()

    def test_staff_navigation_does_not_offer_customer_actions(self):
        with self.client.session_transaction() as session:
            session['employee_role'] = 'Staff'
        response = self.client.get('/')
        self.assertIn(b'href="/store"', response.data)
        self.assertNotIn(b'href="/orders"', response.data)
        self.assertNotIn(b'href="/cart"', response.data)
