# Local setup and account administration

[Project overview](../README.md) · [Testing](testing.md)

## Fresh installation

Python 3.11+ and MySQL 8.0.16+ with enforced CHECK constraints and InnoDB are required by the code/schema. The verification environment uses Python 3.14 and MySQL 8.4 LTS. The three direct runtime dependencies are pinned in `requirements.txt`; transitive dependencies are not locked. There is no Node package installation or frontend build step.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Provision a local MySQL server and an account with access to a new **empty** `retail_auto_parts` schema. Workbench or the MySQL CLI can create it:

```sql
CREATE DATABASE retail_auto_parts CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
```

Use your own local account and credentials; none are supplied. The account needs schema DDL permissions for initialization/migration and ordinary read/write permissions to run the application. Then copy `.env.example` to `.env` only if `.env` does not already exist and fill in your own settings. Generate the Flask secret locally, for example:

```sh
python -c 'import secrets; print(secrets.token_hex(32))'
```

Replace the placeholder `FLASK_SECRET_KEY` in `.env` with that value and fill in the MySQL credentials. Do not use the example placeholders as real credentials. Store the secret only in `.env`. Never paste it into source code, screenshots, issues, or commits.

```sh
flask --app app init-empty-db
python app.py
```

Open **http://127.0.0.1:5001**. Flask serves both backend routes and frontend templates/static assets. No separate frontend server is needed. For a disposable test database instead of a native MySQL installation, see [Docker testing](testing.md#disposable-mysql-with-docker).

`init-empty-db` refuses any non-empty schema. It imports the schema snapshot, applies the additive migration, and inserts synthetic demo rows. Demo and manager passwords start disabled. DDL is not transactional in MySQL: if initialization fails, inspect the new schema; do not attempt to reset an existing database.

| Variable | Purpose |
| --- | --- |
| `FLASK_SECRET_KEY` | Required random Flask session-signing secret |
| `MYSQL_HOST`, `MYSQL_PORT` | MySQL host and port (normally `127.0.0.1:3306`) |
| `MYSQL_USER`, `MYSQL_PASSWORD` | Local MySQL credentials |
| `MYSQL_DATABASE` | Existing or newly created schema |
| `DEMO_MODE` | `true` keeps the shared customer 1 demo workflow; `false` requires customer sign-in |
| `STORE_ID` | Default shopping store before a session chooses a location; defaults to 1 |
| `FLASK_DEBUG` | Defaults to `false`; use debug only for local development |
| `SESSION_COOKIE_SECURE` | Enable for HTTPS; leave false for local HTTP |

`.env`, `.venv`, Python caches, logs, OS metadata, and credential files are excluded by `.gitignore`.

## Existing local installation

Keep your existing `.env` and database. Do **not** re-import the schema or seed data.

```sh
cd /path/to/retail-auto-parts-system
source .venv/bin/activate
python -m pip install -r requirements.txt
flask --app app migrate
python app.py
```

Apply the additive checkout-token migration to each existing installation. Running `migrate` again is harmless for the documented table definition; it does not repair incompatible pre-existing tables. `python app.py` binds to `127.0.0.1:5001`; debug mode is off by default. To reload automatically during local development:

```sh
flask --app app run --host 127.0.0.1 --port 5001 --debug
```

Stop the previously running project server with Ctrl-C before starting another. To diagnose a stale server, inspect `lsof -nP -iTCP:5001 -sTCP:LISTEN` and check that its working directory is this repository. A reloader normally has a parent and a child process; that does not itself indicate two application copies.

## Account and admin setup

Seeded account passwords are disabled. Only supported Werkzeug `scrypt:` / `pbkdf2:` hashes can authenticate; placeholder and plaintext values are rejected. Enable an existing account with a password you choose at the hidden terminal prompt:

```sh
flask --app app set-password --account employee --username YOUR_EXISTING_MANAGER_USERNAME
flask --app app set-password --account customer --username YOUR_EXISTING_CUSTOMER_USERNAME
```

Use the actual username from your database. In a fresh seeded installation these usernames are `manager` and `demo`. Passwords must contain 12–1024 characters. These local commands change only the selected account's hash and preserve its role.

To create an account instead:

```sh
flask --app app create-account --account manager --username YOUR_USERNAME --name "Your Name" --email "you@example.com" --store-id 1
flask --app app create-account --account customer --username CUSTOMER_USERNAME --name "Customer Name" --email "customer@example.com"
```

Visit `/login` and choose Customer or Employee (staff or manager). `/admin/` requires an employee with role `Manager` or `Admin` (case-insensitive). `Staff`, customers, and anonymous users cannot access admin reads or writes. Staff can sign in to their assigned-store workspace. There are no hardcoded admin credentials or public role-assignment controls.

With `DEMO_MODE=true`, anonymous customer activity is shared under customer 1. A signed-in customer always uses their own ID; managers must sign out and use a customer account to shop. Disable demo mode for separated customer accounts. Before any deployment beyond localhost, use HTTPS, turn off debugging/demo mode, use a production WSGI server, and use a shared login rate-limit store. The included rate limit is in memory, per process, intended for the local course demo.
