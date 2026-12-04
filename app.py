import os
import secrets
import hmac
from decimal import Decimal

from db import get_connection, database
from auth import auth, current_customer_id as customer_id
from admin import admin
from commands import register_commands
from orders import restore_inventory, load_order
from returns import returns
from purchasing import purchasing
from payments import payments, insert_pending_payment, valid_amount, valid_method
from customers import customers, current_store_id
from management import management
from reporting import reporting
from deliveries import deliveries

import mysql.connector
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, session, redirect, url_for, flash, abort

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]
app.config.update(
    MYSQL_HOST=os.getenv("MYSQL_HOST", "127.0.0.1"),
    MYSQL_PORT=int(os.getenv("MYSQL_PORT", "3306")),
    MYSQL_USER=os.getenv("MYSQL_USER"),
    MYSQL_PASSWORD=os.getenv("MYSQL_PASSWORD"),
    MYSQL_DATABASE=os.getenv("MYSQL_DATABASE", "retail_auto_parts"),
    DEMO_MODE=os.getenv("DEMO_MODE", "true").lower() == "true",
    STORE_ID=int(os.getenv("STORE_ID", "1")),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true",
    MAX_CONTENT_LENGTH=65536,
)


def get_cart():
    cart = session.get("cart", {})
    if not isinstance(cart, dict) or len(cart) > 100:
        raise ValueError("Your cart is invalid. Please clear it and try again.")
    for key, quantity in cart.items():
        if (not isinstance(key, str) or not key.isascii() or not key.isdecimal()
                or int(key) < 1 or str(int(key)) != key
                or type(quantity) is not int or not 1 <= quantity <= 10):
            raise ValueError("Your cart contains an invalid item or quantity.")
    return dict(cart)


def cart_changed(cart):
    session["cart"] = cart
    session.pop("checkout_token", None)
    session.pop("checkout_prices", None)


def cart_summary():
    items, total = [], Decimal("0.00")
    cart = get_cart()
    if cart:
        with database() as (_, cursor):
            for part_id, quantity in sorted(cart.items(), key=lambda item: int(item[0])):
                cursor.execute("""
                    SELECT p.part_id, p.part_name, p.part_number, p.price,
                           COALESCE(i.quantity_on_hand, 0) AS quantity_on_hand
                    FROM parts p LEFT JOIN inventory i
                        ON i.part_id = p.part_id AND i.store_id = %s
                    WHERE p.part_id = %s
                """, (current_store_id(), int(part_id)))
                part = cursor.fetchone()
                if part is None:
                    raise ValueError("A product in your cart is no longer available. Clear your cart to continue.")
                subtotal = part["price"] * quantity
                total += subtotal
                items.append(dict(part, quantity=quantity, subtotal=subtotal))
    return items, total


def render_checkout(error=None, status=200, address_input=None):
    items, total = cart_summary()
    prices = {str(item["part_id"]): format(item["price"], ".2f") for item in items}
    if error or prices != session.get("checkout_prices"):
        session.pop("checkout_token", None)
    if not error:
        session["checkout_prices"] = prices
        if "checkout_token" not in session:
            session["checkout_token"] = secrets.token_hex(32)
    return render_template("checkout.html", items=items, total=total,
                           shipping_address=address_input if address_input is not None else session.get("shipping_address", ""),
                           checkout_token=session.get("checkout_token", ""),
                           stock_available=all(item["quantity"] <= item["quantity_on_hand"] for item in items),
                           error=error), status


@app.errorhandler(mysql.connector.Error)
def database_error(error):
    app.logger.error("Database operation failed (%s)", getattr(error, "errno", "unknown"))
    return render_template("error.html", title="Temporarily unavailable",
                           message="We could not access the database. Please try again shortly."), 503


@app.errorhandler(ValueError)
def validation_error(error):
    return render_template("error.html", title="Please check your request",
                           message="The request could not be completed. Review your input and try again."), 400


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(405)
@app.errorhandler(413)
@app.errorhandler(500)
def request_error(error):
    return render_template("error.html", title=f"Request unavailable ({error.code})",
                           message="This page or action is unavailable. Return to the shop to continue."), error.code


@app.context_processor
def template_context():
    try:
        count = sum(get_cart().values())
    except ValueError:
        count = 0
    return {"demo_mode": app.config["DEMO_MODE"], "cart_count": count, "store_id": current_store_id()}



def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def protect_forms():
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        expected = session.get("csrf_token", "")
        supplied = request.form.get("csrf_token", "")
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            return render_template("error.html", title="Form expired",
                                   message="Reload the page and try again."), 400


@app.after_request
def prevent_stale_customer_pages(response):
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    return response


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/parts")
def get_parts():
    connection = None
    cursor = None

    try:
        connection = get_connection()

        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT part_id, part_name, part_number, price "
            "FROM parts ORDER BY part_id"
        )

        return jsonify(cursor.fetchall())

    except mysql.connector.Error as error:
        app.logger.error("Parts query failed (MySQL code %s)", error.errno)
        return jsonify({"error": "Unable to load parts"}), 500

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()

@app.route("/catalog")
def catalog():
    search = request.args.get("search", "").strip()[:150]
    sort = request.args.get("sort", "name")
    condition = request.args.get("condition", "")
    stock_only = request.args.get("in_stock") == "1"
    ordering = {"name": "p.part_name, p.part_id", "price_asc": "p.price, p.part_id",
                "price_desc": "p.price DESC, p.part_id"}
    if sort not in ordering:
        sort = "name"
    if condition not in {"NEW", "REBUILT"}:
        condition = ""
    with database() as (_, cursor):
        cursor.execute("""
            SELECT p.part_id, p.part_name, p.part_number, p.price, p.description,
                   p.part_condition, COALESCE(i.quantity_on_hand, 0) AS quantity_on_hand
            FROM parts p LEFT JOIN inventory i
                ON i.part_id = p.part_id AND i.store_id = %s
            WHERE (p.part_name LIKE %s OR p.part_number LIKE %s)
              AND (%s = '' OR p.part_condition = %s)
              AND (%s = 0 OR i.quantity_on_hand > 0)
            ORDER BY """ + ordering[sort],
            (current_store_id(), f"%{search}%", f"%{search}%", condition, condition, int(stock_only)))
        parts = cursor.fetchall()
    return render_template("catalog.html", parts=parts, search=search,
                           sort=sort, condition=condition, stock_only=stock_only)


@app.route("/cart/add/<int:part_id>", methods=["POST"])
def add_to_cart(part_id):
    cart = get_cart()
    quantity = cart.get(str(part_id), 0) + 1
    if len(cart) >= 100 and str(part_id) not in cart:
        flash("Your cart can hold up to 100 different products.", "warning")
        return redirect(url_for("view_cart"))
    with database() as (_, cursor):
        cursor.execute("SELECT quantity_on_hand FROM inventory WHERE store_id = %s AND part_id = %s",
                       (current_store_id(), part_id))
        stock = cursor.fetchone()
    if not stock or quantity > min(stock["quantity_on_hand"], 10):
        flash("That quantity is unavailable. You can order up to 10 of each product, subject to stock.", "warning")
    else:
        cart[str(part_id)] = quantity
        cart_changed(cart)
        flash("Product added to your cart.", "success")
    return redirect(url_for("view_cart"))


@app.route("/cart")
def view_cart():
    try:
        items, total = cart_summary()
    except ValueError as error:
        return render_template("cart.html", items=[], total=Decimal("0"), cart_error=str(error)), 400
    return render_template("cart.html", items=items, total=total)


@app.route("/cart/clear", methods=["POST"])
def clear_cart():
    cart_changed({})
    flash("Your cart has been cleared.", "success")
    return redirect(url_for("view_cart"))


@app.route("/cart/remove/<int:part_id>", methods=["POST"])
def remove_from_cart(part_id):
    cart = get_cart()
    cart.pop(str(part_id), None)
    cart_changed(cart)
    return redirect(url_for("view_cart"))


@app.route("/cart/update/<int:part_id>/<action>", methods=["POST"])
def update_cart(part_id, action):
    if action not in {"increase", "decrease"}:
        abort(400)
    cart = get_cart()
    key = str(part_id)
    if key not in cart:
        abort(404)
    if action == "increase":
        return add_to_cart(part_id)
    if cart[key] == 1:
        cart.pop(key)
    else:
        cart[key] -= 1
    cart_changed(cart)
    return redirect(url_for("view_cart"))


@app.route("/checkout", methods=["GET", "POST"])
def checkout():
    if not get_cart():
        flash("Add a product before checking out.", "info")
        return redirect(url_for("view_cart"))
    if request.method == "GET" and not session.get("shipping_address") and session.get("customer_id"):
        with database() as (_, cursor):
            cursor.execute("SELECT address FROM customers WHERE customer_id=%s", (session['customer_id'],))
            customer = cursor.fetchone()
        if customer and customer['address'] and 10 <= len(customer['address']) <= 255:
            session['shipping_address'] = customer['address']
            session.pop('checkout_token', None)
    if request.method == "POST":
        address = request.form.get("shipping_address", "").strip()
        if not 10 <= len(address) <= 255:
            return render_checkout("Enter a complete shipping address (10–255 characters).", 400, address_input=address)
        if address != session.get("shipping_address"):
            session.pop("checkout_token", None)
        session["shipping_address"] = address
        flash("Shipping address saved. Review your order before placing it.", "success")
        return redirect(url_for("checkout"))
    return render_checkout()


@app.route("/checkout/place-order", methods=["POST"])
def place_demo_order():
    cart = get_cart()
    address = session.get("shipping_address", "").strip()

    if not cart or not 10 <= len(address) <= 255:
        return redirect(url_for("checkout"))

    token = request.form.get("checkout_token", "")
    expected = session.get("checkout_token", "")
    if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
        flash("Your cart or address changed. Review your checkout again.", "warning")
        return redirect(url_for("checkout"))
    current_customer_id = customer_id()
    store_id = current_store_id()
    try:
        payment_method = valid_method(request.form.get("payment_method", "SIMULATED_CARD"))
    except ValueError as error:
        flash(str(error), "warning")
        return redirect(url_for("checkout"))

    connection = None
    cursor = None

    try:
        connection = get_connection()

        connection.start_transaction()
        cursor = connection.cursor(dictionary=True)

        # A concurrent duplicate waits on the unique token, then reads the committed result.
        cursor.execute("""
            INSERT INTO checkout_requests (token, customer_id) VALUES (%s, %s)
            ON DUPLICATE KEY UPDATE token = token
        """, (token, current_customer_id))
        cursor.execute("SELECT customer_id, order_id FROM checkout_requests WHERE token = %s FOR UPDATE", (token,))
        prior = cursor.fetchone()
        if prior["customer_id"] != current_customer_id:
            raise ValueError("Checkout does not belong to this account.")
        if prior["order_id"] is not None:
            connection.commit()
            session.pop("cart", None)
            session.pop("shipping_address", None)
            session.pop("checkout_token", None)
            session.pop("checkout_prices", None)
            session["last_order_id"] = prior["order_id"]
            return redirect(url_for("order_success"))

        order_products = []

        # Check and lock available inventory
        for part_id, quantity in sorted(
            cart.items(), key=lambda item: int(item[0])
        ):
            quantity = int(quantity)

            if not 1 <= quantity <= 10:
                raise ValueError("Invalid product quantity.")

            cursor.execute("""
                SELECT p.part_id, p.part_name, p.price,
                       i.quantity_on_hand
                FROM inventory i
                JOIN parts p ON p.part_id = i.part_id
                WHERE i.store_id = %s AND i.part_id = %s
                FOR UPDATE
            """, (store_id, part_id))

            part = cursor.fetchone()

            if part is None:
                raise ValueError(
                    f"Part {part_id} is not stocked at this store."
                )

            if part["quantity_on_hand"] < quantity:
                raise ValueError(
                    f"Not enough stock for {part['part_name']}."
                )

            prices = session.get("checkout_prices", {})
            if not isinstance(prices, dict) or prices.get(str(part_id)) != format(part["price"], ".2f"):
                session.pop("checkout_token", None)
                raise ValueError("Product prices changed or the price review expired. Review the updated total and place your order again.")

            order_products.append((part, quantity))

        payment_total = valid_amount(sum((part["price"] * quantity for part, quantity in order_products), Decimal("0.00")))

        # Create the customer order
        cursor.execute("""
            INSERT INTO customer_orders
                (customer_id, store_id, order_status, shipping_address)
            VALUES (%s, %s, %s, %s)
        """, (current_customer_id, store_id, "PLACED", address))

        order_id = cursor.lastrowid

        # Save purchased items and deduct inventory
        for part, quantity in order_products:
            cursor.execute("""
                INSERT INTO order_items
                    (order_id, part_id, quantity, unit_price_at_order)
                VALUES (%s, %s, %s, %s)
            """, (
                order_id,
                part["part_id"],
                quantity,
                part["price"]
            ))

            cursor.execute("""
                UPDATE inventory
                SET quantity_on_hand = quantity_on_hand - %s
                WHERE store_id = %s
                  AND part_id = %s
                  AND quantity_on_hand >= %s
            """, (
                quantity,
                store_id,
                part["part_id"],
                quantity
            ))

            if cursor.rowcount != 1:
                raise ValueError("Inventory update failed.")

        # Order, saved prices, stock, and the initial payment succeed or roll back together.
        insert_pending_payment(cursor, order_id, payment_method, payment_total)
        cursor.execute("UPDATE checkout_requests SET order_id = %s WHERE token = %s", (order_id, token))
        connection.commit()

        # Clear cart only after successful database commit
        session.pop("cart", None)
        session.pop("shipping_address", None)
        session.pop("checkout_token", None)
        session.pop("checkout_prices", None)
        session["last_order_id"] = order_id

        return redirect(url_for("order_success"))

    except (mysql.connector.Error, ValueError) as error:
        if connection is not None:
            connection.rollback()

        # Connector messages may contain database identifiers or rejected values.
        app.logger.warning("Demo checkout failed (%s, MySQL code %s)",
                           type(error).__name__, getattr(error, "errno", "n/a"))

        message = (
            str(error) if isinstance(error, ValueError)
            else "Unable to save the order. Please try again."
        )

        flash(message, "danger")
        return redirect(url_for("checkout"))

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()


@app.route("/order-success")
def order_success():
    order_id = session.get("last_order_id")

    if not order_id:
        return redirect(url_for("catalog"))

    order, items, total = load_order(order_id)
    if order["order_status"] == "CANCELLED":
        return redirect(url_for("order_history"))
    return render_template("order_success.html", order=order, items=items, total=total)



@app.route("/orders/<int:order_id>")
def order_details(order_id):
    order, items, total = load_order(order_id)
    return render_template("order_details.html", order=order, items=items, total=total)


@app.route("/orders")
def order_history():
    current_customer_id = customer_id()

    connection = None
    cursor = None

    try:
        connection = get_connection()

        cursor = connection.cursor(dictionary=True)

        cursor.execute("""
            SELECT
                co.order_id,
                co.order_date,
                co.order_status,
                COALESCE(SUM(
                    oi.quantity * oi.unit_price_at_order
                ), 0) AS total
            FROM customer_orders co
            LEFT JOIN order_items oi
                ON co.order_id = oi.order_id
            WHERE co.customer_id = %s
                AND co.order_status <> 'CANCELLED'
            GROUP BY
                co.order_id,
                co.order_date,
                co.order_status
            ORDER BY co.order_date DESC, co.order_id DESC
        """, (current_customer_id,))

        orders = cursor.fetchall()

        return render_template("orders.html", orders=orders)

    except mysql.connector.Error as error:
        app.logger.error("Order history failed (MySQL code %s)", error.errno)
        return database_error(mysql.connector.Error())

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()


@app.route("/orders/<int:order_id>/cancel", methods=["POST"])
def cancel_order(order_id):
    current_customer_id = customer_id()

    connection = None
    cursor = None

    try:
        connection = get_connection()

        connection.start_transaction()
        cursor = connection.cursor(dictionary=True)

        # Lock the order to prevent simultaneous cancellations
        cursor.execute("""
            SELECT order_id, store_id, order_status
            FROM customer_orders
            WHERE order_id = %s AND customer_id = %s
            FOR UPDATE
        """, (order_id, current_customer_id))

        order = cursor.fetchone()

        if order is None:
            connection.rollback()
            flash("Order not found in your account.", "warning")
            return redirect(url_for("order_history"))

        if order["order_status"] != "PLACED":
            connection.rollback()
            flash("Only placed orders can be cancelled. This order was not changed.", "warning")
            return redirect(url_for("order_history"))

        restore_inventory(cursor, order)

        # Preserve order history, but mark the order cancelled
        cursor.execute("""
            UPDATE customer_orders
            SET order_status = 'CANCELLED'
            WHERE order_id = %s
              AND customer_id = %s
              AND order_status = 'PLACED'
        """, (order_id, current_customer_id))

        if cursor.rowcount != 1:
            raise ValueError("Could not cancel order.")

        connection.commit()
        flash("Order cancelled. Stock has been restored.", "success")
        return redirect(url_for("order_history"))

    except (mysql.connector.Error, ValueError) as error:
        if connection is not None:
            connection.rollback()

        app.logger.warning("Order cancellation failed (%s, MySQL code %s)",
                           type(error).__name__, getattr(error, "errno", "n/a"))
        flash("Unable to cancel the order. No changes were saved. Please try again.", "danger")
        return redirect(url_for("order_history"))

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()



app.register_blueprint(auth)
app.register_blueprint(admin)
app.register_blueprint(returns)
app.register_blueprint(purchasing)
app.register_blueprint(payments)
app.register_blueprint(customers)
app.register_blueprint(management)
app.register_blueprint(reporting)
app.register_blueprint(deliveries)
register_commands(app)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
