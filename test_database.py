"""The tests' own database: support_test, next to support in the same Postgres.

Tests and evals empty and refill their database on every run, so they must never
run against `support` (the one you use in Swagger and DBeaver). Call
use_test_database() at the very top of a test file, before anything imports
`database`: from then on every connection in this process goes to support_test (database.py
checks the USE_TEST_DATABASE flag this sets).

    import test_database
    test_database.use_test_database()   # create it if needed, migrate it
    test_database.reset()               # the seed data, every table emptied first
"""

import os
import sys

import psycopg
from dotenv import load_dotenv
from sqlalchemy.engine import make_url


def use_test_database():
    if "database" in sys.modules:
        # database.py has already built its engine from DATABASE_URL: too late to switch.
        raise RuntimeError("use_test_database() must run before `database` is imported")

    load_dotenv()
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        raise RuntimeError("TEST_DATABASE_URL is missing: add it to .env (see .env.example)")
    name = make_url(url).database
    # A guard against a copy-paste mistake that would empty the real database.
    if not name or not name.endswith("_test"):
        raise RuntimeError(f"TEST_DATABASE_URL must name a database ending in _test, not {name!r}")

    _create_if_missing(url, name)
    # database.py and migrations/env.py read this flag and connect to TEST_DATABASE_URL.
    os.environ["USE_TEST_DATABASE"] = "1"
    _migrate()


def reset():
    """Every table emptied, then the fake store data (seed.py)."""
    from seed import seed
    seed()


def _create_if_missing(url, name):
    # CREATE DATABASE can't run inside the database it creates: connect to the
    # server's default "postgres" database to do it.
    server = make_url(url).set(drivername="postgresql", database="postgres")
    dsn = server.render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as connection:
        exists = connection.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                                    (name,)).fetchone()
        if not exists:
            connection.execute(f'CREATE DATABASE "{name}"')


def _migrate():
    """Bring the test database's tables up to the latest migration."""
    from alembic import command
    from alembic.config import Config

    root = os.path.dirname(os.path.abspath(__file__))
    config = Config(os.path.join(root, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(root, "migrations"))
    command.upgrade(config, "head")


def print_table(title, query):
    """Print the result of a SQL query as a simple aligned table (for test output)."""
    from sqlalchemy import text
    from database import engine

    with engine.connect() as connection:
        result = connection.execute(text(query))
        headers = list(result.keys())
        rows = result.fetchall()
    print(f"\n=== {title} ({len(rows)} rows) ===")
    if not rows:
        print("(empty)")
        return
    cells = [["-" if value is None else str(value) for value in row] for row in rows]
    widths = [max(len(h), *(len(line[i]) for line in cells)) for i, h in enumerate(headers)]
    print("  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print("  ".join("-" * w for w in widths))
    for line in cells:
        print("  ".join(cell.ljust(w) for cell, w in zip(line, widths)))
