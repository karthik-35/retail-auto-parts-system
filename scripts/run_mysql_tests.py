"""Create a fresh synthetic schema, run integration tests, and leave it for inspection.

No DROP, DELETE, TRUNCATE, or write to the development schema is performed.
The database user needs CREATE DATABASE permission on retail_auto_parts_test_*.
"""
import os
from pathlib import Path
import secrets
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
import mysql.connector


def main():
    name = 'retail_auto_parts_test_' + uuid4().hex[:12]
    try:
        connection = mysql.connector.connect(
            host=os.getenv('MYSQL_HOST', '127.0.0.1'), port=int(os.getenv('MYSQL_PORT', '3306')),
            user=os.getenv('MYSQL_USER'), password=os.getenv('MYSQL_PASSWORD'), connection_timeout=5,
        )
        cursor = connection.cursor()
        # Generated identifier contains only this literal prefix and hexadecimal characters.
        cursor.execute('CREATE DATABASE `' + name + '` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci')
        cursor.close()
        connection.close()
    except mysql.connector.Error as error:
        print(f'Isolated database creation failed (MySQL code {error.errno}). No development data was modified.')
        return 1
    os.environ['RUN_MYSQL_TESTS'] = '1'
    os.environ['TEST_MYSQL_DATABASE'] = name
    # A clean clone needs no local Flask configuration to run isolated tests.
    os.environ.setdefault('FLASK_SECRET_KEY', secrets.token_hex(32))
    from app import app
    app.config.update(MYSQL_DATABASE=name, TESTING=True, DEMO_MODE=True, STORE_ID=1)
    result = app.test_cli_runner().invoke(args=['init-empty-db'])
    if result.exit_code:
        print(result.output)
        print('Inspect the isolated schema:', name)
        return 1
    print('Isolated synthetic schema:', name, flush=True)
    suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests'), pattern='test_mysql.py')
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print('Test schema retained for inspection:', name)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
