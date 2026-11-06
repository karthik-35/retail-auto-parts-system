import os
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

import mysql.connector
from werkzeug.exceptions import NotFound

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app
from deliveries import delivery_fields, load_delivery, save_delivery


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.connection=MagicMock()
        self.cursor=self.connection.cursor.return_value
        mocked=patch('mysql.connector.connect',return_value=self.connection)
        mocked.start()
        self.addCleanup(mocked.stop)
        self.form=dict(expected_order_status='PLACED',expected_delivery_id='0',expected_tracking='',expected_date='',
                       expected_delivery_date='2026-11-10',tracking_number='TEST-TRACK')
        self.order=dict(order_id=1,order_status='PLACED',order_date=datetime(2026,11,6))

    def test_invalid_dates_and_tracking(self):
        for value in ['bad','2026-02-30','20261106','2026-W45-5','0001-01-01']:
            with self.subTest(date=value),self.assertRaises(ValueError):
                delivery_fields({'expected_delivery_date':value})
        for tracking in ['a'*101,'TEST\n123']:
            with self.subTest(tracking=tracking),self.assertRaises(ValueError):
                delivery_fields({'tracking_number':tracking})
        self.assertEqual(delivery_fields({}),(None,None))

    def test_final_orders_cannot_gain_delivery(self):
        for status in ['CANCELLED','DELIVERED']:
            self.cursor.fetchone.side_effect=[{**self.order,'order_status':status},None]
            with app.app_context(),self.assertRaisesRegex(ValueError,'read-only'):
                save_delivery(1,self.form)
        self.connection.commit.assert_not_called()
        self.assertEqual(self.connection.rollback.call_count,2)

    def test_stale_order_form_rolls_back_before_write(self):
        self.cursor.fetchone.side_effect=[{**self.order,'order_status':'PROCESSING'},None]
        with app.app_context(),self.assertRaisesRegex(ValueError,'changed'):
            save_delivery(1,self.form)
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_called_once()
        self.assertTrue(all(call.args[0].lstrip().startswith('SELECT') for call in self.cursor.execute.call_args_list))

    def test_database_failure_rolls_back_and_closes(self):
        self.cursor.fetchone.side_effect=[self.order,None]
        self.cursor.execute.side_effect=[None,None,mysql.connector.DatabaseError('synthetic failure')]
        with app.app_context(),self.assertRaises(mysql.connector.DatabaseError):
            save_delivery(1,self.form)
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()
        self.connection.close.assert_called_once()

    def test_customer_query_is_scoped_and_unknown_order_is_404(self):
        self.cursor.fetchone.return_value=None
        with app.app_context(),self.assertRaises(NotFound):
            load_delivery(10,customer=7)
        query,params=self.cursor.execute.call_args.args
        self.assertIn('co.customer_id=%s',query)
        self.assertEqual(params,(10,7))

    def test_delivery_requires_login_even_in_demo_mode(self):
        app.config['DEMO_MODE']=True
        self.assertEqual(app.test_client().get('/orders/1/delivery').status_code,302)
        self.cursor.execute.assert_not_called()
