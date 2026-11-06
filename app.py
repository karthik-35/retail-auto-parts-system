import os
import secrets
import hmac

import mysql.connector
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, session, redirect, url_for, flash

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")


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
            return "Your form expired. Reload the page and try again.", 400


@app.after_request
def prevent_stale_customer_pages(response):
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    return response


@app.route("/")
def home():
    return "Retail Auto Parts System is running!"


@app.route("/parts")
def get_parts():
    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(
            host=os.getenv("MYSQL_HOST"),
            port=int(os.getenv("MYSQL_PORT", "3306")),
            user=os.getenv("MYSQL_USER"),
            password=os.getenv("MYSQL_PASSWORD"),
            database=os.getenv("MYSQL_DATABASE")
        )

        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            "SELECT part_id, part_name, part_number, price "
            "FROM parts ORDER BY part_id"
        )

        return jsonify(cursor.fetchall())

    except mysql.connector.Error:
        app.logger.exception("Database connection or query failed")
        return jsonify({"error": "Unable to load parts"}), 500

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()

@app.route("/catalog")
def catalog():
    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(
            host=os.getenv("MYSQL_HOST"),
            port=int(os.getenv("MYSQL_PORT", "3306")),
            user=os.getenv("MYSQL_USER"),
            password=os.getenv("MYSQL_PASSWORD"),
            database=os.getenv("MYSQL_DATABASE")
        )

        cursor = connection.cursor(dictionary=True)

        search = request.args.get("search", "").strip()

        cursor.execute("""
            SELECT part_id, part_name, part_number, price
            FROM parts
            WHERE part_name LIKE %s OR part_number LIKE %s
            ORDER BY part_id
        """, (f"%{search}%", f"%{search}%"))

        parts = cursor.fetchall()

        return render_template(
            "catalog.html",
            parts=parts,
            search=search
        )

    except mysql.connector.Error:
        app.logger.exception("Could not load catalog")
        return "Unable to load the parts catalog.", 500

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()

@app.route("/cart/add/<int:part_id>", methods=["POST"])
def add_to_cart(part_id):
    cart = session.get("cart", {})

    product_id = str(part_id)
    cart[product_id] = min(cart.get(product_id, 0) + 1, 10)

    session["cart"] = cart

    return redirect(url_for("view_cart"))



@app.route("/cart")
def view_cart():
    cart = session.get("cart", {})
    items = []
    total = 0

    connection = None
    cursor = None

    try:
        if cart:
            connection = mysql.connector.connect(
                host=os.getenv("MYSQL_HOST"),
                port=int(os.getenv("MYSQL_PORT", "3306")),
                user=os.getenv("MYSQL_USER"),
                password=os.getenv("MYSQL_PASSWORD"),
                database=os.getenv("MYSQL_DATABASE")
            )

            cursor = connection.cursor(dictionary=True)

            for part_id, quantity in cart.items():
                cursor.execute("""
                    SELECT part_name, price
                    FROM parts
                    WHERE part_id = %s
                """, (part_id,))

                part = cursor.fetchone()

                if part:
                    quantity = int(quantity)
                    price = part["price"]
                    subtotal = price * quantity
                    total += subtotal

                    items.append({
                        "part_id": part_id,
                        "name": part["part_name"],
                        "price": f"{price:.2f}",
                        "quantity": quantity,
                        "subtotal": f"{subtotal:.2f}"
                    })

        return render_template(
            "cart.html",
            items=items,
            total=f"{total:.2f}"
        )

    except mysql.connector.Error:
        app.logger.exception("Could not load shopping cart")
        return "Unable to load shopping cart.", 500

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()

@app.route("/cart/remove/<int:part_id>", methods=["POST"])
def remove_from_cart(part_id):
    cart = session.get("cart", {})

    cart.pop(str(part_id), None)

    session["cart"] = cart

    return redirect(url_for("view_cart"))

@app.route("/cart/update/<int:part_id>/<action>", methods=["POST"])
def update_cart(part_id, action):
    cart = session.get("cart", {})
    product_id = str(part_id)

    if product_id in cart:
        quantity = int(cart[product_id])

        if action == "increase":
            cart[product_id] = min(quantity + 1, 10)

        elif action == "decrease":
            if quantity > 1:
                cart[product_id] = quantity - 1
            else:
                cart.pop(product_id)

        session["cart"] = cart

    return redirect(url_for("view_cart"))


@app.route("/checkout", methods=["GET", "POST"])
def checkout():
    if not session.get("cart"):
        return redirect(url_for("view_cart"))

    saved = False
    error = None

    if request.method == "POST":
        address = request.form.get("shipping_address", "").strip()

        if len(address) < 10:
            error = "Please enter a complete shipping address."
        else:
            session["shipping_address"] = address
            saved = True

    return render_template(
        "checkout.html",
        saved=saved,
        error=error,
        shipping_address=session.get("shipping_address", "")
    )



@app.route("/checkout/place-order", methods=["POST"])
def place_demo_order():
    cart = session.get("cart", {})
    address = session.get("shipping_address", "").strip()

    if not cart or len(address) < 10:
        return redirect(url_for("checkout"))

    # Temporary demo IDs. We will add customer login later.
    customer_id = 1
    store_id = 1

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(
            host=os.getenv("MYSQL_HOST"),
            port=int(os.getenv("MYSQL_PORT", "3306")),
            user=os.getenv("MYSQL_USER"),
            password=os.getenv("MYSQL_PASSWORD"),
            database=os.getenv("MYSQL_DATABASE")
        )

        connection.start_transaction()
        cursor = connection.cursor(dictionary=True)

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

            order_products.append((part, quantity))

        # Create the customer order
        cursor.execute("""
            INSERT INTO customer_orders
                (customer_id, store_id, order_status, shipping_address)
            VALUES (%s, %s, %s, %s)
        """, (customer_id, store_id, "PLACED", address))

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

        connection.commit()

        # Clear cart only after successful database commit
        session.pop("cart", None)
        session.pop("shipping_address", None)
        session["last_order_id"] = order_id

        return redirect(url_for("order_success"))

    except (mysql.connector.Error, ValueError) as error:
        if connection is not None:
            connection.rollback()

        app.logger.warning("Demo checkout failed: %s", error)

        message = (
            str(error) if isinstance(error, ValueError)
            else "Unable to save the order. Please try again."
        )

        return render_template(
            "checkout.html",
            saved=False,
            error=message,
            shipping_address=address
        ), 400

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

    return render_template("order_success.html", order_id=order_id)



@app.route("/orders")
def order_history():
    # Temporary demo customer until login is implemented
    customer_id = 1

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(
            host=os.getenv("MYSQL_HOST"),
            port=int(os.getenv("MYSQL_PORT", "3306")),
            user=os.getenv("MYSQL_USER"),
            password=os.getenv("MYSQL_PASSWORD"),
            database=os.getenv("MYSQL_DATABASE")
        )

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
        """, (customer_id,))

        orders = cursor.fetchall()

        return render_template("orders.html", orders=orders)

    except mysql.connector.Error:
        app.logger.exception("Could not load order history")
        return "Unable to load order history.", 500

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()


@app.route("/orders/<int:order_id>/cancel", methods=["POST"])
def cancel_order(order_id):
    # Demo customer until authentication is implemented
    customer_id = 1

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(
            host=os.getenv("MYSQL_HOST"),
            port=int(os.getenv("MYSQL_PORT", "3306")),
            user=os.getenv("MYSQL_USER"),
            password=os.getenv("MYSQL_PASSWORD"),
            database=os.getenv("MYSQL_DATABASE")
        )

        connection.start_transaction()
        cursor = connection.cursor(dictionary=True)

        # Lock the order to prevent simultaneous cancellations
        cursor.execute("""
            SELECT order_id, store_id, order_status
            FROM customer_orders
            WHERE order_id = %s AND customer_id = %s
            FOR UPDATE
        """, (order_id, customer_id))

        order = cursor.fetchone()

        if order is None:
            connection.rollback()
            flash("Order not found in your account.", "warning")
            return redirect(url_for("order_history"))

        if order["order_status"] != "PLACED":
            connection.rollback()
            flash("Only placed orders can be cancelled. This order was not changed.", "warning")
            return redirect(url_for("order_history"))

        # Find purchased products and quantities
        cursor.execute("""
            SELECT part_id, quantity
            FROM order_items
            WHERE order_id = %s
            ORDER BY part_id
        """, (order_id,))

        items = cursor.fetchall()

        if not items:
            raise ValueError("Order has no items.")

        # Restore stock to the original store
        for item in items:
            if item["quantity"] <= 0:
                raise ValueError("Invalid purchased quantity.")
            cursor.execute("""
                UPDATE inventory
                SET quantity_on_hand = quantity_on_hand + %s
                WHERE store_id = %s AND part_id = %s
            """, (
                item["quantity"],
                order["store_id"],
                item["part_id"]
            ))

            if cursor.rowcount != 1:
                raise ValueError("Could not restore inventory.")

        # Preserve order history, but mark the order cancelled
        cursor.execute("""
            UPDATE customer_orders
            SET order_status = 'CANCELLED'
            WHERE order_id = %s
              AND customer_id = %s
              AND order_status = 'PLACED'
        """, (order_id, customer_id))

        if cursor.rowcount != 1:
            raise ValueError("Could not cancel order.")

        connection.commit()
        flash("Order cancelled. Stock has been restored.", "success")
        return redirect(url_for("order_history"))

    except (mysql.connector.Error, ValueError):
        if connection is not None:
            connection.rollback()

        app.logger.exception("Order cancellation failed")
        flash("Unable to cancel the order. No changes were saved. Please try again.", "danger")
        return redirect(url_for("order_history"))

    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None and connection.is_connected():
            connection.close()



if __name__ == "__main__":
    app.run(debug=True, port=5001)
