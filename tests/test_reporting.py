import os
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

os.environ.setdefault('FLASK_SECRET_KEY', 'isolated-test-secret')
from app import app
from reporting import report_period


class ReportTests(unittest.TestCase):
    def test_calendar_period_boundaries(self):
        for period, value, expected in [
            ('day','2024-02-29',('2024-02-29','2024-03-01')),
            ('week','2026-01-01',('2025-12-29','2026-01-05')),
            ('month','2024-02-15',('2024-02-01','2024-03-01')),
            ('month','2026-12-31',('2026-12-01','2027-01-01')),
        ]:
            with self.subTest(period=period, value=value):
                self.assertEqual(report_period(period,value),tuple(date.fromisoformat(v) for v in expected))

    def test_invalid_periods_and_dates(self):
        for period,value in [('year','2026-01-01'),('day','2026-02-30'),('month','9999-12-31'),('day','20260101'),('day','2026-W45-5'),('day','0001-01-01')]:
            with self.subTest(period=period,value=value), self.assertRaises(ValueError):
                report_period(period,value)

    def test_invalid_filter_renders_feedback_without_running_report_queries(self):
        app.config.update(TESTING=True)
        client=app.test_client()
        with client.session_transaction() as session:
            session['employee_id']=1
        connection=MagicMock()
        cursor=connection.cursor.return_value
        cursor.fetchone.return_value=dict(employee_id=1,employee_role='Manager',store_id=1)
        cursor.fetchall.return_value=[]
        with patch('mysql.connector.connect',return_value=connection):
            response=client.get('/admin/reports?date=not-a-date')
        self.assertEqual(response.status_code,400)
        self.assertIn(b'Enter a valid report date',response.data)
        self.assertEqual(cursor.execute.call_count,2)

    def test_staff_cannot_read_reports(self):
        client=app.test_client()
        with client.session_transaction() as session:
            session['employee_id']=1
        connection=MagicMock()
        connection.cursor.return_value.fetchone.return_value=dict(employee_role='Staff')
        with patch('mysql.connector.connect',return_value=connection):
            self.assertEqual(client.get('/admin/reports').status_code,403)
