"""Read-only, dated parts and personnel reports over the existing schema."""
from datetime import date, timedelta

from flask import Blueprint, abort, render_template, request

from admin import integer
from auth import admin_required
from db import database

reporting = Blueprint('reporting', __name__)


def report_period(period, value):
    if period not in {'day', 'week', 'month'}:
        raise ValueError('Choose a daily, weekly, or monthly report.')
    try:
        anchor = date.fromisoformat(value)
        if value != anchor.isoformat() or not 1001 <= anchor.year <= 9998:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError('Enter a valid report date (YYYY-MM-DD, years 1001–9998).') from None
    if period == 'day':
        start, end = anchor, anchor + timedelta(days=1)
    elif period == 'week':
        start = anchor - timedelta(days=anchor.weekday())
        end = start + timedelta(days=7)
    else:
        start = anchor.replace(day=1)
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start, end


@reporting.route('/admin/reports')
@admin_required
def index():
    period = request.args.get('period', 'day')
    anchor = request.args.get('date', date.today().isoformat())
    error = None
    try:
        start, end = report_period(period, anchor)
        store_id = integer(request.args.get('store_id', '0'))
    except ValueError as exc:
        error = str(exc)
        start = end = None
        store_id = 0
    parts, employees, orders = [], [], []
    with database() as (_, cursor):
        cursor.execute('SELECT store_id,store_name FROM stores ORDER BY store_id')
        stores = cursor.fetchall()
        if not error:
            if store_id and not any(row['store_id'] == store_id for row in stores):
                abort(404)
            # Aggregate each fact table before joining: payment retries cannot multiply sales.
            cursor.execute('''
                SELECT co.order_status,COUNT(*) AS orders,COALESCE(SUM(order_totals.total),0) AS total
                FROM customer_orders co
                LEFT JOIN (SELECT order_id,SUM(quantity*unit_price_at_order) AS total
                           FROM order_items GROUP BY order_id) order_totals ON order_totals.order_id=co.order_id
                WHERE co.order_date >= %s AND co.order_date < %s AND (%s=0 OR co.store_id=%s)
                GROUP BY co.order_status ORDER BY co.order_status
            ''', (start, end, store_id, store_id))
            orders = cursor.fetchall()
            cursor.execute('''
                SELECT s.store_id,s.store_name,p.part_id,p.part_name,p.part_number,p.part_condition,
                       COALESCE(i.quantity_on_hand,0) AS quantity_on_hand,
                       COALESCE(i.reorder_level,5) AS reorder_level,
                       COALESCE(sales.units,0) AS units,COALESCE(sales.value,0) AS value
                FROM stores s CROSS JOIN parts p
                LEFT JOIN inventory i ON i.store_id=s.store_id AND i.part_id=p.part_id
                LEFT JOIN (
                    SELECT co.store_id,oi.part_id,SUM(oi.quantity) AS units,
                           SUM(oi.quantity*oi.unit_price_at_order) AS value
                    FROM order_items oi JOIN customer_orders co ON co.order_id=oi.order_id
                    WHERE co.order_date >= %s AND co.order_date < %s AND co.order_status <> 'CANCELLED'
                    GROUP BY co.store_id,oi.part_id
                ) sales ON sales.store_id=s.store_id AND sales.part_id=p.part_id
                WHERE (%s=0 OR s.store_id=%s) ORDER BY s.store_id,p.part_name,p.part_id
            ''', (start, end, store_id, store_id))
            parts = cursor.fetchall()
            cursor.execute('''
                SELECT e.employee_id,e.full_name,e.employee_role,s.store_name,
                       COALESCE(activity.orders,0) AS orders,COALESCE(activity.received,0) AS received,
                       COALESCE(activity.cancelled,0) AS cancelled
                FROM employees e JOIN stores s ON s.store_id=e.store_id
                LEFT JOIN (
                    SELECT placed_by_employee_id,COUNT(*) AS orders,
                           SUM(order_status='RECEIVED') AS received,SUM(order_status='CANCELLED') AS cancelled
                    FROM supplier_orders WHERE order_date >= %s AND order_date < %s
                    GROUP BY placed_by_employee_id
                ) activity ON activity.placed_by_employee_id=e.employee_id
                WHERE (%s=0 OR e.store_id=%s) ORDER BY s.store_id,e.full_name,e.employee_id
            ''', (start, end, store_id, store_id))
            employees = cursor.fetchall()
    return render_template('admin/reports.html', period=period, anchor=anchor, start=start,
                           last_day=end-timedelta(days=1) if end else None, store_id=store_id,
                           stores=stores, parts=parts, employees=employees, orders=orders, error=error), (400 if error else 200)
