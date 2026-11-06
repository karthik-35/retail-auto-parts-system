"""Connections are short-lived; transaction ownership stays with each operation."""
from contextlib import contextmanager

import mysql.connector
from flask import current_app


def get_connection():
    return mysql.connector.connect(
        host=current_app.config['MYSQL_HOST'],
        port=current_app.config['MYSQL_PORT'],
        user=current_app.config['MYSQL_USER'],
        password=current_app.config['MYSQL_PASSWORD'],
        database=current_app.config['MYSQL_DATABASE'],
        connection_timeout=5,
    )


@contextmanager
def database(transaction=False):
    connection = get_connection()
    cursor = None
    try:
        if transaction:
            connection.start_transaction()
        cursor = connection.cursor(dictionary=True)
        yield connection, cursor
        if transaction:
            connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()
