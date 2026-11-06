"""Local maintenance commands. Never print configuration or password hashes."""
from pathlib import Path

import click
import mysql.connector
from werkzeug.security import generate_password_hash

from db import database

SQL_DIR = Path(__file__).parent / 'sql'


def sql_statements(path):
    source = '\n'.join(line for line in path.read_text().splitlines() if not line.lstrip().startswith('--'))
    return [statement.strip() for statement in source.split(';') if statement.strip()]


def register_commands(app):
    @app.cli.command('migrate')
    def migrate():
        """Apply the additive checkout-token migration (no destructive DDL)."""
        try:
            with database() as (connection, cursor):
                cursor.execute((SQL_DIR / '001_checkout_requests.sql').read_text())
                connection.commit()
            click.echo('Checkout token table is ready.')
        except mysql.connector.Error:
            raise click.ClickException('Migration failed. Check database access and the documented schema.') from None

    @app.cli.command('init-empty-db')
    def init_empty_db():
        """Create tables and demo seed rows, only if the configured schema is empty."""
        try:
            with database() as (connection, cursor):
                cursor.execute('SHOW TABLES')
                if cursor.fetchall():
                    raise click.ClickException('Refusing to initialize a non-empty schema. Use migrate for an existing project database.')
                for filename in ('schema.sql', '001_checkout_requests.sql', 'seed.sql'):
                    for statement in sql_statements(SQL_DIR / filename):
                        cursor.execute(statement)
                connection.commit()
            click.echo('Empty schema initialized. Demo accounts have disabled passwords; use set-password to enable login.')
        except mysql.connector.Error:
            raise click.ClickException('Initialization failed. DDL may have partially completed; inspect this new schema before retrying.') from None

    @app.cli.command('set-password')
    @click.option('--account', type=click.Choice(['customer', 'employee']), required=True)
    @click.option('--username', required=True)
    @click.password_option(confirmation_prompt=True)
    def set_password(account, username, password):
        """Set a password on one existing account; enter it at the hidden prompt."""
        if not 12 <= len(password) <= 1024:
            raise click.ClickException('Use a password between 12 and 1024 characters.')
        try:
            with database(transaction=True) as (_, cursor):
                # Table names come solely from the CLI choice, never user-provided SQL.
                if account == 'customer':
                    cursor.execute('SELECT customer_id FROM customers WHERE username = %s FOR UPDATE', (username,))
                else:
                    cursor.execute('SELECT employee_id FROM employees WHERE username = %s FOR UPDATE', (username,))
                if cursor.fetchone() is None:
                    raise click.ClickException('No account with that username exists.')
                hashed = generate_password_hash(password)
                if account == 'customer':
                    cursor.execute('UPDATE customers SET password_hash = %s WHERE username = %s', (hashed, username))
                else:
                    cursor.execute('UPDATE employees SET password_hash = %s WHERE username = %s', (hashed, username))
            click.echo('Password updated. Existing roles were preserved.')
        except mysql.connector.Error:
            raise click.ClickException('Password update failed; no password change was saved.') from None

    @app.cli.command('create-account')
    @click.option('--account', type=click.Choice(['customer', 'manager']), required=True)
    @click.option('--username', required=True)
    @click.option('--name', required=True)
    @click.option('--email', required=True)
    @click.option('--store-id', type=click.IntRange(1), default=1)
    @click.password_option(confirmation_prompt=True)
    def create_account(account, username, name, email, store_id, password):
        """Create a customer or manager account locally with a prompted password."""
        if (not 1 <= len(username.strip()) <= 80 or not 1 <= len(name.strip()) <= 120
                or '@' not in email or len(email) > 150 or not 12 <= len(password) <= 1024):
            raise click.ClickException('Check field lengths, email, and password (12–1024 characters).')
        try:
            with database(transaction=True) as (_, cursor):
                values = (name.strip(), email.strip(), username.strip(), generate_password_hash(password))
                if account == 'customer':
                    cursor.execute('INSERT INTO customers (full_name, email, username, password_hash) VALUES (%s, %s, %s, %s)', values)
                else:
                    cursor.execute("INSERT INTO employees (full_name, email, username, password_hash, store_id, employee_role) VALUES (%s, %s, %s, %s, %s, 'Manager')", values + (store_id,))
            click.echo('Account created.')
        except mysql.connector.Error:
            raise click.ClickException('Account not created. Check unique username/email and an existing store.') from None
