"""The connection to PostgreSQL.

Everything that reads or writes Postgres goes through `engine` (one pool of
connections for the whole app) and `Session` (one unit of work: open, do the
queries, commit or roll back, close).

Which database: DATABASE_URL from .env, or TEST_DATABASE_URL when the process is
a test run (test_database.use_test_database() sets USE_TEST_DATABASE=1).
"""

import os

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

load_dotenv()


def database_url():
    """The address to connect to. Also used by migrations/env.py, so tests migrate
    the same database they use."""
    if os.environ.get("USE_TEST_DATABASE") == "1":
        # A separate flag, not a changed DATABASE_URL: other modules reload .env with
        # override=True, which would quietly put the real address back.
        url = os.environ.get("TEST_DATABASE_URL")
        if not url:
            raise RuntimeError("TEST_DATABASE_URL is missing: add it to .env (see .env.example)")
        name = make_url(url).database
        # A guard against a copy-paste mistake that would empty the real database.
        if not name or not name.endswith("_test"):
            raise RuntimeError(f"TEST_DATABASE_URL must name a database ending in _test, "
                               f"not {name!r}")
        return url
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is missing: add it to .env (see .env.example)")
    return url


DATABASE_URL = database_url()

# pool_pre_ping: check a pooled connection still works before using it
# (e.g. after "dev down" and "dev up" the old connections are dead).
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args={"connect_timeout": 5})

# expire_on_commit=False: objects keep their values after commit, so a repository
# can return them once its session is closed.
Session = sessionmaker(engine, expire_on_commit=False)
