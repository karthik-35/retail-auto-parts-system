"""Payment validation, access boundaries, and transaction failure regressions."""
import os
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

import mysql.connector
from werkzeug.exceptions import NotFound

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app
from payments import change_status, create_attempt, valid_amount


class PaymentTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, DEMO_MODE=True, STORE_ID=1)
        self.client = app.test_client()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.cursor.rowcount = 1
        self.connect = patch('mysql.connector.connect', return_value=self.connection)
        self.connect.start()
        self.addCleanup(self.connect.stop)
        self.context = app.app_context()
        self.context.push()
        self.addCleanup(self.context.pop)
        self.manager = {'employee_id': 4, 'employee_role': 'Manager', 'full_name': 'Test Manager', 'store_id': 1}
        with self.client.session_transaction() as session:
            session.update(employee_id=4, csrf_token='token')

    def statements(self, fragment):
        return [c for c in self.cursor.execute.call_args_list if fragment in c.args[0]]

    def record(self, status='PENDING', payment_id=8, amount='25.00'):
        return {'payment_id': payment_id, 'order_id': 12, 'payment_status': status, 'amount': Decimal(amount)}

    def given_status(self, status='PENDING', order_status='PLACED', records=None):
        self.cursor.fetchone.side_effect = [{'order_id': 12}, {'order_id': 12, 'order_status': order_status}]
        self.cursor.fetchall.side_effect = [records if records is not None else [self.record(status)],
                                           [{'quantity': 2, 'unit_price_at_order': Decimal('12.50')}]]

    def given_creation(self, records=None, order_status='PLACED'):
        self.cursor.fetchone.return_value = {'order_id': 12, 'order_status': order_status}
        self.cursor.fetchall.side_effect = [records or [], [{'quantity': 2, 'unit_price_at_order': Decimal('12.50')}]]

    def test_amount_bounds_and_fractional_cents(self):
        for value in ('-0.01', '100000000', '0.001', 'NaN', 'Infinity'):
            with self.assertRaises(ValueError, msg=value):
                valid_amount(Decimal(value))
        for value in ('0.00', '25.10', '99999999.99'):
            self.assertEqual(valid_amount(Decimal(value)), Decimal(value))

    def test_invalid_methods_and_versions_do_not_open_transactions(self):
        for method, version in [('CARD', '0'), ('CASH', ''), ('CASH', '-1'), ('CASH', '１２'),
                                ('CASH', '2147483648'), ('CASH', '1 OR 1=1')]:
            with self.assertRaises(ValueError):
                create_attempt(12, method, version)
        self.connection.start_transaction.assert_not_called()

    def test_legacy_order_gets_full_amount_and_generated_reference(self):
        self.given_creation()
        create_attempt(12, 'CASH', '0')
        params = self.statements('INSERT INTO payments')[0].args[1]
        self.assertEqual(params[:3], (12, 'CASH', Decimal('25.00')))
        self.assertRegex(params[3], r'^DEMO-[a-f0-9]{32}$')
        calls = self.cursor.execute.call_args_list
        self.assertIn('customer_orders', calls[0].args[0])
        self.assertIn('FOR UPDATE', calls[0].args[0])
        self.assertTrue(all('FOR UPDATE' in call.args[0] for call in calls[:-1]))
        self.connection.commit.assert_called_once()

    def test_existing_pending_successful_and_refunded_block_new_attempts(self):
        for status in ('PENDING', 'SUCCESS', 'REFUNDED'):
            self.given_creation([self.record(status)])
            with self.assertRaises(ValueError):
                create_attempt(12, 'CASH', '8')
        self.assertFalse(self.statements('INSERT INTO'))
        self.connection.commit.assert_not_called()

    def test_retry_uses_new_row_only_after_failed_attempt_and_current_version(self):
        self.given_creation([self.record('FAILED')])
        create_attempt(12, 'SIMULATED_CARD', '8')
        self.assertEqual(len(self.statements('INSERT INTO payments')), 1)
        self.assertFalse(self.statements('UPDATE payments'))
        self.given_creation([self.record('FAILED')])
        with self.assertRaises(ValueError):
            create_attempt(12, 'CASH', '0')
        self.assertEqual(len(self.statements('INSERT INTO payments')), 1)

    def test_cancelled_and_empty_orders_cannot_get_new_attempts(self):
        self.given_creation(order_status='CANCELLED')
        with self.assertRaises(ValueError):
            create_attempt(12, 'CASH', '0')
        self.given_creation()
        self.cursor.fetchall.side_effect = [[], []]
        with self.assertRaises(ValueError):
            create_attempt(12, 'CASH', '0')
        self.assertFalse(self.statements('INSERT INTO'))

    def test_success_uses_saved_total_and_guarded_update(self):
        self.given_status()
        change_status(8, 'SUCCESS', 'PENDING')
        call = self.statements('UPDATE payments')[0]
        self.assertEqual(call.args[1], ('SUCCESS', 8, 'PENDING'))
        self.assertIn('AND payment_status = %s', call.args[0])
        self.assertFalse(self.statements('inventory'))
        self.connection.commit.assert_called_once()

    def test_all_invalid_or_stale_transitions_roll_back(self):
        allowed = {('PENDING', 'SUCCESS'), ('PENDING', 'FAILED'), ('SUCCESS', 'REFUNDED')}
        for current in ('PENDING', 'SUCCESS', 'FAILED', 'REFUNDED'):
            for target in ('PENDING', 'SUCCESS', 'FAILED', 'REFUNDED', 'BOGUS'):
                if (current, target) in allowed:
                    continue
                self.given_status(current)
                with self.assertRaises(ValueError, msg=(current, target)):
                    change_status(8, target, current)
        self.given_status('SUCCESS')
        with self.assertRaises(ValueError):
            change_status(8, 'FAILED', 'PENDING')
        self.assertFalse(self.statements('UPDATE payments'))

    def test_cancelled_order_and_mismatched_amount_cannot_be_successful(self):
        self.given_status(order_status='CANCELLED')
        with self.assertRaises(ValueError):
            change_status(8, 'SUCCESS', 'PENDING')
        self.given_status(records=[self.record(amount='24.99')])
        with self.assertRaises(ValueError):
            change_status(8, 'SUCCESS', 'PENDING')
        self.assertFalse(self.statements('UPDATE payments'))

    def test_legacy_duplicate_success_is_rejected_even_after_refund(self):
        for status in ('SUCCESS', 'REFUNDED'):
            self.given_status(records=[self.record(), self.record(status, payment_id=9)])
            with self.assertRaises(ValueError):
                change_status(8, 'SUCCESS', 'PENDING')
        self.assertFalse(self.statements('UPDATE payments'))

    def test_refund_is_record_only_and_failure_does_not_require_order_total(self):
        for current, target in [('SUCCESS', 'REFUNDED'), ('PENDING', 'FAILED')]:
            self.given_status(current, order_status='CANCELLED')
            change_status(8, target, current)
        self.assertFalse(self.statements('order_items'))
        self.assertFalse(self.statements('inventory'))
        self.assertFalse(self.statements('UPDATE customer_orders'))
        self.assertEqual(self.connection.commit.call_count, 2)

    def test_missing_records_return_not_found(self):
        self.cursor.fetchone.return_value = None
        with self.assertRaises(NotFound):
            create_attempt(12, 'CASH', '0')
        with self.assertRaises(NotFound):
            change_status(8, 'FAILED', 'PENDING')
        self.connection.commit.assert_not_called()

    def test_failed_insert_rolls_back_new_attempt(self):
        self.given_creation()
        def execute(sql, params):
            if 'INSERT INTO payments' in sql:
                raise mysql.connector.IntegrityError('synthetic constraint failure')
        self.cursor.execute.side_effect = execute
        with self.assertRaises(mysql.connector.Error):
            create_attempt(12, 'CASH', '0')
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()

    def test_zero_updated_rows_roll_back_status(self):
        self.given_status()
        self.cursor.rowcount = 0
        with self.assertRaises(ValueError):
            change_status(8, 'FAILED', 'PENDING')
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()

    def test_customer_pages_require_login_even_with_demo_enabled(self):
        for path in ('/payments', '/orders/12/payments'):
            self.assertEqual(self.client.get(path).status_code, 403)
        with self.client.session_transaction() as session:
            session.pop('employee_id')
        for path in ('/payments', '/orders/12/payments'):
            self.assertIn('/login', self.client.get(path).location)
        self.connection.cursor.assert_not_called()

    def test_customer_history_is_scoped_and_has_no_write_controls(self):
        with self.client.session_transaction() as session:
            session.pop('employee_id')
            session['customer_id'] = 7
        self.cursor.fetchall.return_value = [dict(self.record(), payment_method='CASH', payment_date='2026-11-06',
                                                  transaction_reference='DEMO-test', order_status='PLACED')]
        response = self.client.get('/payments?customer_id=99')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.cursor.execute.call_args.args[1], (7,))
        self.assertIn(b'$25.00', response.data)
        self.assertNotIn(b'Mark success', response.data)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_all_payment_writes_require_post_and_csrf(self):
        for path in ('/admin/payments/8/status', '/admin/orders/12/payments/create'):
            self.assertEqual(self.client.get(path).status_code, 405)
            self.assertEqual(self.client.post(path).status_code, 400)
        self.connection.cursor.assert_not_called()

    def test_staff_and_customers_cannot_manage_payments(self):
        for record in (None, dict(self.manager, employee_role='Staff')):
            self.cursor.fetchone.return_value = record
            self.assertEqual(self.client.post('/admin/payments/8/status', data={'csrf_token': 'token'}).status_code, 403)
        with self.client.session_transaction() as session:
            session.pop('employee_id')
            session['customer_id'] = 7
        self.assertEqual(self.client.post('/admin/orders/12/payments/create', data={'csrf_token': 'token'}).status_code, 403)
        self.connection.commit.assert_not_called()

    def test_status_filter_is_bound_and_unknown_filter_is_ignored(self):
        self.cursor.fetchone.return_value = self.manager
        self.cursor.fetchall.return_value = []
        self.assertEqual(self.client.get('/admin/payments?status=FAILED').status_code, 200)
        self.assertEqual(self.cursor.execute.call_args.args[1], ('FAILED', 'FAILED'))
        self.client.get('/admin/payments?status=DROP%20TABLE%20parts')
        self.assertEqual(self.cursor.execute.call_args.args[1], ('', ''))

    def test_manager_form_cannot_choose_amount_or_reference(self):
        self.cursor.fetchone.return_value = self.manager
        with patch('payments.create_attempt') as create:
            response = self.client.post('/admin/orders/12/payments/create', data={'csrf_token': 'token',
                'payment_method': 'CASH', 'payment_version': '0', 'amount': '0.01', 'transaction_reference': 'forged'})
        self.assertTrue(response.location.endswith('/admin/orders/12/payments'))
        create.assert_called_once_with(12, 'CASH', '0')

    def test_database_exception_is_hidden_and_status_is_rolled_back(self):
        self.given_status()
        self.cursor.fetchone.side_effect = [self.manager, {'order_id': 12}, {'order_id': 12, 'order_status': 'PLACED'}]
        def execute(sql, params):
            if 'UPDATE payments' in sql:
                raise mysql.connector.Error('PRIVATE DATABASE DETAIL')
        self.cursor.execute.side_effect = execute
        response = self.client.post('/admin/payments/8/status', data={'csrf_token': 'token',
            'expected_status': 'PENDING', 'payment_status': 'FAILED'})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b'PRIVATE DATABASE DETAIL', response.data)
        self.connection.rollback.assert_called_once()
