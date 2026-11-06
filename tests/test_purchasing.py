"""Purchase-order validation, authorization, and transactional rollback regressions."""
import os
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

import mysql.connector
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import Forbidden, NotFound

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app
from purchasing import parse_order, create_order, change_status


class PurchasingTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, DEMO_MODE=True, STORE_ID=1)
        self.client = app.test_client()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.cursor.rowcount = 1
        self.connect = patch('mysql.connector.connect', return_value=self.connection)
        self.connect.start()
        self.addCleanup(self.connect.stop)
        self.manager = {'employee_id': 4, 'employee_role': 'Manager', 'full_name': 'Test Manager', 'store_id': 1}
        with self.client.session_transaction() as session:
            session.update(employee_id=4, csrf_token='token')
        self.context = app.app_context()
        self.context.push()
        self.addCleanup(self.context.pop)

    def form(self):
        return MultiDict({'csrf_token': 'token', 'supplier_id': '2', 'store_id': '5',
                          'creation_version': '0', 'part_id': '7', 'quantity_7': '3', 'unit_cost_7': '4.25'})

    def statements(self, fragment):
        return [c for c in self.cursor.execute.call_args_list if fragment in c.args[0]]

    def given_creation(self):
        self.cursor.fetchone.side_effect = [self.manager, None, {'supplier_id': 2}, {'store_id': 5}, {'supplier_id': 2}]
        self.cursor.lastrowid = 12

    def given_order(self, status='PLACED', lines=None):
        self.cursor.fetchone.return_value = {'supplier_order_id': 12, 'store_id': 5, 'order_status': status}
        self.cursor.fetchall.return_value = [{'part_id': 7, 'quantity': 3}] if lines is None else lines

    def test_parse_uses_exact_costs_and_sorts_unique_parts(self):
        form = self.form()
        form.add('part_id', '3')
        form.update({'quantity_3': '2', 'unit_cost_3': '0.10'})
        supplier, store, version, lines = parse_order(form)
        self.assertEqual((supplier, store, version), (2, 5, 0))
        self.assertEqual(lines, [(3, 2, Decimal('0.10')), (7, 3, Decimal('4.25'))])

    def test_empty_duplicate_and_too_many_lines_are_rejected(self):
        for selected in ([], ['7', '7'], ['7'] * 101):
            form = self.form()
            form.setlist('part_id', selected)
            with self.assertRaises(ValueError):
                parse_order(form)

    def test_invalid_quantities_are_rejected(self):
        for value in ('', '0', '-1', '1.5', '1e3', '1000001', '１２', '7 OR 1=1'):
            form = self.form()
            form['quantity_7'] = value
            with self.assertRaises(ValueError, msg=value):
                parse_order(form)

    def test_invalid_costs_are_rejected_and_zero_is_allowed(self):
        for value in ('', '-1', 'NaN', 'Infinity', '1e3', '1.001', '100000000', '1; DROP TABLE parts'):
            form = self.form()
            form['unit_cost_7'] = value
            with self.assertRaises(ValueError, msg=value):
                parse_order(form)
        form = self.form()
        form['unit_cost_7'] = '0'
        self.assertEqual(parse_order(form)[3][0][2], Decimal('0.00'))

    def test_invalid_supplier_store_part_and_version_are_rejected(self):
        for key, value in [('supplier_id', '0'), ('store_id', '-1'), ('part_id', 'bad'), ('creation_version', ''), ('creation_version', '-1')]:
            form = self.form()
            form[key] = value
            with self.assertRaises(ValueError):
                parse_order(form)

    def test_creation_records_manager_and_cost_without_modifying_inventory(self):
        self.given_creation()
        result = create_order(4, 2, 5, 0, [(7, 3, Decimal('4.25'))])
        self.assertEqual(result, 12)
        self.assertEqual(self.statements('INSERT INTO supplier_orders')[0].args[1], (2, 5, 4))
        self.assertEqual(self.statements('INSERT INTO supplier_order_items')[0].args[1], (12, 7, 3, Decimal('4.25')))
        self.assertFalse(self.statements('inventory'))
        self.connection.commit.assert_called_once()

    def test_stale_creation_form_rolls_back_without_creating_order(self):
        self.cursor.fetchone.side_effect = [self.manager, {'supplier_order_id': 12}]
        with self.assertRaises(ValueError):
            create_order(4, 2, 5, 0, [(7, 3, Decimal('4.25'))])
        self.assertFalse(self.statements('INSERT INTO'))
        self.connection.rollback.assert_called_once()

    def test_creation_rechecks_manager_role_inside_transaction(self):
        for employee in (None, {'employee_role': 'Staff'}):
            self.cursor.fetchone.return_value = employee
            with self.assertRaises(Forbidden):
                create_order(4, 2, 5, 0, [(7, 3, Decimal('4.25'))])
        self.connection.commit.assert_not_called()

    def test_missing_supplier_store_or_wrong_supplier_part_is_rejected(self):
        for records in ([self.manager, None, None],
                        [self.manager, None, {'supplier_id': 2}, None],
                        [self.manager, None, {'supplier_id': 2}, {'store_id': 5}, None],
                        [self.manager, None, {'supplier_id': 2}, {'store_id': 5}, {'supplier_id': 99}]):
            self.cursor.fetchone.side_effect = records
            with self.assertRaises(ValueError):
                create_order(4, 2, 5, 0, [(7, 3, Decimal('4.25'))])
        self.assertFalse(self.statements('INSERT INTO'))
        self.connection.commit.assert_not_called()

    def test_item_insert_failure_rolls_back_order_header(self):
        self.given_creation()
        def execute(sql, params):
            if 'INSERT INTO supplier_order_items' in sql:
                raise mysql.connector.IntegrityError('synthetic failure')
        self.cursor.execute.side_effect = execute
        with self.assertRaises(mysql.connector.Error):
            create_order(4, 2, 5, 0, [(7, 3, Decimal('4.25'))])
        self.assertTrue(self.statements('INSERT INTO supplier_orders'))
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()

    def test_receiving_locks_order_and_adds_to_original_store(self):
        self.given_order()
        change_status(12, 'RECEIVED')
        first = self.cursor.execute.call_args_list[0]
        self.assertIn('FOR UPDATE', first.args[0])
        self.assertEqual(first.args[1], (12,))
        inventory = self.statements('INSERT INTO inventory')[0]
        self.assertEqual(inventory.args[1], (5, 7, 3, 3))
        self.assertNotIn('reorder_level', inventory.args[0])
        final = self.statements('UPDATE supplier_orders')[0]
        self.assertIn("order_status = 'PLACED'", final.args[0])
        self.assertEqual(final.args[1], ('RECEIVED', 12))
        self.connection.commit.assert_called_once()

    def test_received_and_cancelled_orders_cannot_be_received_or_cancelled_again(self):
        for status in ('RECEIVED', 'CANCELLED'):
            for target in ('RECEIVED', 'CANCELLED'):
                self.given_order(status)
                with self.assertRaises(ValueError):
                    change_status(12, target)
        self.assertFalse(self.statements('INSERT INTO inventory'))
        self.connection.commit.assert_not_called()

    def test_cancellation_preserves_items_and_stock(self):
        self.given_order()
        change_status(12, 'CANCELLED')
        self.assertFalse(self.statements('inventory'))
        self.assertFalse(self.statements('DELETE'))
        self.assertFalse(self.statements('supplier_order_items'))
        self.connection.commit.assert_called_once()

    def test_empty_or_invalid_legacy_order_cannot_be_received(self):
        for lines in ([], [{'part_id': 7, 'quantity': 0}], [{'part_id': 7, 'quantity': -2}]):
            self.given_order(lines=lines)
            with self.assertRaises(ValueError):
                change_status(12, 'RECEIVED')
        self.assertFalse(self.statements('INSERT INTO inventory'))
        self.connection.commit.assert_not_called()

    def test_missing_order_and_invalid_transition_are_rejected(self):
        self.cursor.fetchone.return_value = None
        with self.assertRaises(NotFound):
            change_status(12, 'RECEIVED')
        with self.assertRaises(ValueError):
            change_status(12, 'PLACED')
        self.connection.commit.assert_not_called()

    def test_status_failure_rolls_back_inventory(self):
        self.given_order()
        self.cursor.rowcount = 0
        with self.assertRaises(ValueError):
            change_status(12, 'RECEIVED')
        self.assertTrue(self.statements('INSERT INTO inventory'))
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()

    def test_database_error_is_hidden_and_entire_receipt_is_rolled_back(self):
        self.given_order()
        order = self.cursor.fetchone.return_value
        self.cursor.fetchone.side_effect = [self.manager, order]
        def execute(sql, params):
            if 'UPDATE supplier_orders' in sql:
                raise mysql.connector.Error('PRIVATE DATABASE DETAIL')
        self.cursor.execute.side_effect = execute
        response = self.client.post('/admin/supplier-orders/12/receive', data={'csrf_token': 'token'})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b'PRIVATE DATABASE DETAIL', response.data)
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()

    def test_staff_customer_and_revoked_manager_cannot_write(self):
        for employee in (None, {'employee_role': 'Staff'}):
            self.cursor.fetchone.return_value = employee
            self.assertEqual(self.client.post('/admin/supplier-orders/new', data=self.form()).status_code, 403)
        with self.client.session_transaction() as session:
            session.pop('employee_id')
            session['customer_id'] = 1
        self.assertEqual(self.client.post('/admin/supplier-orders/12/receive', data={'csrf_token': 'token'}).status_code, 403)
        self.connection.commit.assert_not_called()

    def test_all_supplier_writes_require_csrf_and_actions_require_post(self):
        for path in ('/admin/supplier-orders/new', '/admin/supplier-orders/12/receive', '/admin/supplier-orders/12/cancel'):
            self.assertEqual(self.client.post(path).status_code, 400)
        for path in ('/admin/supplier-orders/12/receive', '/admin/supplier-orders/12/cancel'):
            self.assertEqual(self.client.get(path).status_code, 405)
        self.connection.cursor.assert_not_called()

    def test_route_attributes_creation_to_authenticated_manager(self):
        self.cursor.fetchone.return_value = self.manager
        data = self.form()
        data['placed_by_employee_id'] = '99'
        with patch('purchasing.create_order', return_value=12) as create:
            response = self.client.post('/admin/supplier-orders/new', data=data)
        self.assertTrue(response.location.endswith('/admin/supplier-orders/12'))
        self.assertEqual(create.call_args.args[0], 4)

    def test_status_filter_is_bound_and_unknown_status_is_ignored(self):
        self.cursor.fetchone.return_value = self.manager
        self.cursor.fetchall.return_value = []
        response = self.client.get('/admin/supplier-orders?status=RECEIVED')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.cursor.execute.call_args.args[1], ('RECEIVED', 'RECEIVED'))
        self.client.get('/admin/supplier-orders?status=DROP%20TABLE%20parts')
        self.assertNotIn('DROP', self.cursor.execute.call_args.args[0])
        self.assertEqual(self.cursor.execute.call_args.args[1], ('', ''))

    def test_detail_uses_saved_supplier_cost_and_disables_final_order_actions(self):
        self.cursor.fetchone.side_effect = [self.manager, {'supplier_order_id': 12, 'order_status': 'RECEIVED', 'store_id': 5,
            'supplier_name': 'Test Supplier', 'store_name': 'Test Store', 'street_address': '1 Test St', 'city': 'Chicago',
            'state_code': 'IL', 'order_date': '2026-11-06', 'placed_by_name': None}]
        self.cursor.fetchall.return_value = [{'part_name': 'Test Part', 'part_number': 'TP-7', 'quantity': 3,
                                              'unit_cost': Decimal('4.25'), 'subtotal': Decimal('12.75')}]
        response = self.client.get('/admin/supplier-orders/12')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'$12.75', response.data)
        self.assertNotIn(b'Receive complete delivery', response.data)
        self.assertNotIn(b'Cancel purchase order', response.data)
        self.assertIn('soi.unit_cost', self.cursor.execute.call_args.args[0])
