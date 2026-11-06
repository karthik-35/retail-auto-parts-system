"""Return authorization, validation, and rollback regressions without live DB writes."""
import os
import unittest
from unittest.mock import MagicMock, patch

import mysql.connector

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app


class ReturnTests(unittest.TestCase):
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
            session.update(csrf_token='token', customer_id=9)
        self.order = {'order_id': 10, 'store_id': 5, 'order_status': 'SHIPPED'}

    def request_return(self, **overrides):
        data = {'csrf_token': 'token', 'quantity': '1', 'reason': 'Incorrect part', 'return_version': '0'}
        data.update(overrides)
        return self.client.post('/orders/10/items/2/returns', data=data)

    def given_item(self, quantity=3, records=None, status='SHIPPED'):
        self.order['order_status'] = status
        self.cursor.fetchone.side_effect = [self.order, {'quantity': quantity}]
        self.cursor.fetchall.return_value = records or []

    def manager(self):
        with self.client.session_transaction() as session:
            session.pop('customer_id', None)
            session['employee_id'] = 8
        return {'employee_id': 8, 'full_name': 'Test Manager', 'employee_role': 'Manager', 'store_id': 1}

    def given_review(self, status='REQUESTED', purchased=3, records=None, order_status='SHIPPED'):
        manager = self.manager()
        self.order['order_status'] = order_status
        self.cursor.fetchone.side_effect = [manager, {'order_id': 10}, self.order,
                                           {'return_id': 6, 'part_id': 2, 'quantity': 2, 'return_status': status},
                                           {'quantity': purchased}]
        self.cursor.fetchall.return_value = records or []

    def review(self, decision='APPROVED'):
        return self.client.post('/admin/returns/6/review', data={'csrf_token': 'token', 'decision': decision})

    def writes(self, fragment):
        return [c for c in self.cursor.execute.call_args_list if fragment in c.args[0]]

    def test_demo_customer_must_sign_in_for_every_return_route(self):
        with self.client.session_transaction() as session:
            session.pop('customer_id')
        for path in ('/returns', '/orders/10/returns'):
            self.assertIn('/login', self.client.get(path).location)
        self.assertIn('/login', self.request_return().location)
        self.connection.cursor.assert_not_called()

    def test_employee_cannot_submit_customer_return(self):
        self.manager()
        self.assertEqual(self.request_return().status_code, 403)
        self.connection.cursor.assert_not_called()

    def test_other_customer_order_and_unpurchased_item_are_not_found(self):
        for rows in ([None], [self.order, None]):
            self.cursor.fetchone.side_effect = rows
            self.assertEqual(self.request_return().status_code, 404)
        self.connection.commit.assert_not_called()
        self.assertFalse(self.writes('INSERT INTO'))

    def test_request_scopes_and_locks_order_then_saves_without_stock_change(self):
        self.given_item()
        response = self.request_return(reason="Part didn't fit")
        self.assertTrue(response.location.endswith('/orders/10/returns'))
        first = self.cursor.execute.call_args_list[0]
        self.assertIn('FOR UPDATE', first.args[0])
        self.assertEqual(first.args[1], (10, 9))
        insert = self.writes('INSERT INTO customer_returns')[0]
        self.assertEqual(insert.args[1], (10, 2, 1, "Part didn't fit"))
        self.assertNotIn("Part didn't fit", insert.args[0])
        self.assertFalse(self.writes('UPDATE inventory'))
        self.connection.commit.assert_called_once()

    def test_only_shipped_and_delivered_orders_are_eligible(self):
        for status in ('PLACED', 'PROCESSING', 'CANCELLED'):
            self.given_item(status=status)
            self.request_return()
        self.assertFalse(self.writes('INSERT INTO'))
        self.connection.commit.assert_not_called()
        self.given_item(status='DELIVERED')
        self.request_return()
        self.connection.commit.assert_called_once()

    def test_invalid_quantities_form_versions_and_reasons_do_not_reach_database(self):
        for value in ('0', '-1', '1.5', 'abc', '', '2147483648', '１'):
            self.request_return(quantity=value)
        for value in ('-1', 'abc', '', '99999999999'):
            self.request_return(return_version=value)
        for value in ('', '   ', 'x' * 256):
            self.request_return(reason=value)
        self.connection.cursor.assert_not_called()

    def test_excessive_quantity_is_rejected(self):
        self.given_item(quantity=2)
        self.request_return(quantity='3')
        self.connection.rollback.assert_called_once()
        self.assertFalse(self.writes('INSERT INTO'))

    def test_pending_request_blocks_a_second_request(self):
        self.given_item(records=[{'return_id': 5, 'quantity': 1, 'return_status': 'REQUESTED'}])
        self.request_return(return_version='5')
        self.assertFalse(self.writes('INSERT INTO'))
        self.connection.rollback.assert_called_once()

    def test_old_form_replay_remains_rejected_after_any_decision(self):
        for status in ('REQUESTED', 'APPROVED', 'REJECTED', 'COMPLETED'):
            self.given_item(records=[{'return_id': 5, 'quantity': 1, 'return_status': status}])
            self.request_return(return_version='0')
        self.assertFalse(self.writes('INSERT INTO'))
        self.connection.commit.assert_not_called()

    def test_accepted_and_completed_quantities_consume_return_allowance(self):
        for status in ('APPROVED', 'COMPLETED'):
            self.given_item(quantity=3, records=[{'return_id': 5, 'quantity': 2, 'return_status': status}])
            self.request_return(quantity='2', return_version='5')
        self.assertFalse(self.writes('INSERT INTO'))

    def test_rejection_releases_allowance_for_a_fresh_request(self):
        self.given_item(quantity=3, records=[{'return_id': 5, 'quantity': 3, 'return_status': 'REJECTED'}])
        self.request_return(quantity='3', return_version='5')
        self.connection.commit.assert_called_once()

    def test_history_query_is_customer_scoped(self):
        self.cursor.fetchall.return_value = []
        self.assertEqual(self.client.get('/returns').status_code, 200)
        query, params = self.cursor.execute.call_args.args
        self.assertIn('co.customer_id = %s', query)
        self.assertEqual(params, (9,))

    def test_approval_restores_original_store_and_changes_status_in_one_transaction(self):
        self.given_review()
        self.assertEqual(self.review().status_code, 302)
        self.connection.start_transaction.assert_called_once()
        self.assertEqual(self.writes('UPDATE inventory')[0].args[1], (2, 5, 2))
        update = self.writes('UPDATE customer_returns')[0]
        self.assertIn("return_status = 'REQUESTED'", update.args[0])
        self.assertEqual(update.args[1], ('APPROVED', 6))
        self.connection.commit.assert_called_once()

    def test_rejection_does_not_restore_stock_even_for_legacy_ineligible_order(self):
        self.given_review(order_status='CANCELLED')
        self.review('REJECTED')
        self.assertFalse(self.writes('UPDATE inventory'))
        self.connection.commit.assert_called_once()

    def test_already_reviewed_requests_cannot_be_reversed_or_restocked(self):
        for status in ('APPROVED', 'REJECTED', 'COMPLETED'):
            self.given_review(status=status)
            self.review()
        self.assertFalse(self.writes('UPDATE inventory'))
        self.connection.commit.assert_not_called()

    def test_approval_revalidates_legacy_over_return_totals(self):
        self.given_review(purchased=3, records=[{'quantity': 2, 'return_status': 'COMPLETED'}])
        self.review()
        self.assertFalse(self.writes('UPDATE inventory'))
        self.connection.rollback.assert_called_once()

    def test_approval_requires_shipped_order(self):
        self.given_review(order_status='PLACED')
        self.review()
        self.assertFalse(self.writes('UPDATE inventory'))
        self.connection.rollback.assert_called_once()

    def test_missing_inventory_leaves_request_pending(self):
        self.given_review()
        self.cursor.rowcount = 0
        self.review()
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()
        self.assertFalse(self.writes('UPDATE customer_returns'))

    def test_status_update_failure_rolls_back_stock_and_hides_database_exception(self):
        self.given_review()
        def execute(sql, params):
            if 'UPDATE customer_returns' in sql:
                raise mysql.connector.Error('PRIVATE DATABASE DETAIL')
        self.cursor.execute.side_effect = execute
        response = self.review()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b'PRIVATE DATABASE DETAIL', response.data)
        self.assertTrue(self.writes('UPDATE inventory'))
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()

    def test_customer_and_staff_cannot_review(self):
        self.assertEqual(self.review().status_code, 403)
        self.manager()
        self.cursor.fetchone.return_value = {'employee_role': 'Staff'}
        self.assertEqual(self.review().status_code, 403)
        self.connection.commit.assert_not_called()

    def test_csrf_and_post_are_required(self):
        for path in ('/orders/10/items/2/returns', '/admin/returns/6/review'):
            self.assertEqual(self.client.post(path).status_code, 400)
            self.assertEqual(self.client.get(path).status_code, 405)
        self.connection.cursor.assert_not_called()

    def test_invalid_manager_decision_makes_no_changes(self):
        self.cursor.fetchone.return_value = self.manager()
        self.review('COMPLETED')
        self.connection.start_transaction.assert_not_called()
        self.connection.commit.assert_not_called()
