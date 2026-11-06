"""Order regressions use mocks and never connect to the development database."""
import os
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app


class OrderTests(unittest.TestCase):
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
            session['csrf_token'] = 'test-token'

    def post_cancel(self, order_id=7):
        return self.client.post(f'/orders/{order_id}/cancel', data={'csrf_token': 'test-token'})

    def given_order(self, status='PLACED'):
        self.cursor.fetchone.side_effect = [{'order_id': 7, 'store_id': 1, 'order_status': status}, None]
        self.cursor.fetchall.return_value = [{'part_id': 2, 'quantity': 3}]

    def test_history_filters_cancelled_in_database_and_is_not_cached(self):
        self.cursor.fetchall.return_value = [{'order_id': 3, 'order_date': '2026-11-05', 'order_status': 'SHIPPED', 'total': Decimal('25')}]
        response = self.client.get('/orders')
        self.assertEqual(response.status_code, 200)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("co.order_status <> 'CANCELLED'", sql)
        self.assertIn('co.customer_id = %s', sql)
        self.assertEqual(params, (1,))
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertNotIn(b'Cancel Order', response.data)

    def test_cancellation_locks_owned_order_restores_and_commits(self):
        self.given_order()
        response = self.post_cancel()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith('/orders'))
        statements = self.cursor.execute.call_args_list
        self.assertIn('FOR UPDATE', statements[0].args[0])
        self.assertEqual(statements[0].args[1], (7, 1))
        restore = [c for c in statements if 'UPDATE inventory' in c.args[0]]
        self.assertEqual(len(restore), 1)
        self.assertEqual(restore[0].args[1], (3, 1, 2))
        self.connection.commit.assert_called_once()
        self.connection.rollback.assert_not_called()
        with self.client.session_transaction() as session:
            self.assertIn('Stock has been restored', session['_flashes'][0][1])

    def test_shipped_delivered_processing_and_repeat_cancel_do_not_restore(self):
        for status in ('SHIPPED', 'DELIVERED', 'PROCESSING', 'CANCELLED'):
            with self.subTest(status=status):
                self.cursor.reset_mock()
                self.connection.reset_mock()
                self.given_order(status)
                self.post_cancel()
                self.connection.commit.assert_not_called()
                self.connection.rollback.assert_called_once()
                self.assertFalse(any('UPDATE inventory' in c.args[0] for c in self.cursor.execute.call_args_list))

    def test_foreign_or_missing_order_is_not_modified(self):
        self.cursor.fetchone.return_value = None
        self.post_cancel()
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once()

    def test_missing_inventory_rolls_back_everything(self):
        self.given_order()
        self.cursor.rowcount = 0
        self.post_cancel()
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once()

    def test_empty_order_rolls_back(self):
        self.given_order()
        self.cursor.fetchall.return_value = []
        self.post_cancel()
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once()

    def test_post_requires_csrf(self):
        response = self.client.post('/orders/7/cancel')
        self.assertEqual(response.status_code, 400)
        self.connection.cursor.assert_not_called()

    def test_get_cannot_cancel(self):
        self.assertEqual(self.client.get('/orders/7/cancel').status_code, 405)
        self.connection.cursor.assert_not_called()


if __name__ == '__main__':
    unittest.main()
