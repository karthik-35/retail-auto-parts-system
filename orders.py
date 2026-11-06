"""Shared transaction steps. Call only after locking the customer_orders row."""
from decimal import Decimal
from flask import abort
from auth import current_customer_id
from db import database

VALID_TRANSITIONS = {
    'PLACED': ('PROCESSING', 'CANCELLED'),
    'PROCESSING': ('SHIPPED',),
    'SHIPPED': ('DELIVERED',),
    'DELIVERED': (),
    'CANCELLED': (),
}


def restore_inventory(cursor, order):
    cursor.execute('SELECT delivery_status FROM deliveries WHERE order_id = %s FOR UPDATE', (order['order_id'],))
    delivery = cursor.fetchone()
    if delivery and delivery['delivery_status'] in {'SHIPPED', 'DELIVERED'}:
        raise ValueError('This order has already shipped and cannot be cancelled.')
    cursor.execute('SELECT part_id, quantity FROM order_items WHERE order_id = %s ORDER BY part_id', (order['order_id'],))
    items = cursor.fetchall()
    if not items:
        raise ValueError('Order has no items.')
    for item in items:
        if item['quantity'] <= 0:
            raise ValueError('Invalid purchased quantity.')
        # UPDATE locks the inventory row; a missing row must roll back the entire cancellation.
        cursor.execute('UPDATE inventory SET quantity_on_hand = quantity_on_hand + %s WHERE store_id = %s AND part_id = %s',
                       (item['quantity'], order['store_id'], item['part_id']))
        if cursor.rowcount != 1:
            raise ValueError('Could not restore inventory.')
    cursor.execute("UPDATE deliveries SET delivery_status = 'CANCELLED' WHERE order_id = %s AND delivery_status = 'PENDING'", (order['order_id'],))
    # Pending attempts cannot complete after cancellation. Successful records need explicit manager review.
    cursor.execute("UPDATE payments SET payment_status = 'FAILED' WHERE order_id = %s AND payment_status = 'PENDING'", (order['order_id'],))


def transition_order(cursor, order, target):
    if target not in VALID_TRANSITIONS.get(order['order_status'], ()):
        raise ValueError('That status change is not allowed. Refresh the order and try again.')
    if target == 'CANCELLED':
        restore_inventory(cursor, order)
    elif target in {'SHIPPED', 'DELIVERED'}:
        cursor.execute('SELECT delivery_id, delivery_status FROM deliveries WHERE order_id = %s FOR UPDATE', (order['order_id'],))
        delivery = cursor.fetchone()
        if delivery and delivery['delivery_status'] in {'CANCELLED', 'DELIVERED'}:
            raise ValueError('The delivery status conflicts with this update. Review the delivery record first.')
        if delivery is None:
            if target == 'SHIPPED':
                cursor.execute("INSERT INTO deliveries (order_id, delivery_status, shipped_date) VALUES (%s, 'SHIPPED', CURRENT_DATE)", (order['order_id'],))
            else:
                cursor.execute("INSERT INTO deliveries (order_id, delivery_status, delivered_date) VALUES (%s, 'DELIVERED', CURRENT_DATE)", (order['order_id'],))
        elif target == 'SHIPPED':
            cursor.execute("UPDATE deliveries SET delivery_status = 'SHIPPED', shipped_date = COALESCE(shipped_date, CURRENT_DATE) WHERE order_id = %s", (order['order_id'],))
        else:
            cursor.execute("UPDATE deliveries SET delivery_status = 'DELIVERED', delivered_date = CURRENT_DATE WHERE order_id = %s", (order['order_id'],))
    cursor.execute('UPDATE customer_orders SET order_status = %s WHERE order_id = %s AND order_status = %s',
                   (target, order['order_id'], order['order_status']))
    if cursor.rowcount != 1:
        raise ValueError('The order changed. Refresh and try again.')


def load_order(order_id, admin=False):
    with database() as (_, cursor):
        query = "SELECT order_id, customer_id, store_id, order_date, order_status, shipping_address FROM customer_orders WHERE order_id = %s"
        params = (order_id,)
        if not admin:
            query += " AND customer_id = %s"
            params += (current_customer_id(),)
        cursor.execute(query, params)
        order = cursor.fetchone()
        if order is None:
            abort(404)
        cursor.execute("""
            SELECT p.part_id, p.part_name, p.part_number, oi.quantity,
                   oi.unit_price_at_order, oi.quantity * oi.unit_price_at_order AS subtotal
            FROM order_items oi JOIN parts p ON p.part_id = oi.part_id
            WHERE oi.order_id = %s ORDER BY oi.part_id
        """, (order_id,))
        items = cursor.fetchall()
    return order, items, sum((item["subtotal"] for item in items), Decimal("0.00"))


