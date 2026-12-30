"""The connection to PostgreSQL (DATABASE_URL in .env).

Everything that reads or writes Postgres goes through `engine` (one pool of
connections for the whole app) and `Session` (one unit of work: open, do the
queries, commit or roll back, close).
"""

import os

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

load_dotenv()

DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing: add it to .env (see .env.example)")

# pool_pre_ping: check a pooled connection still works before using it
# (e.g. after "dev down" and "dev up" the old connections are dead).
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args={"connect_timeout": 5})

# expire_on_commit=False: objects keep their values after commit, so a repository
# can return them once its session is closed.
Session = sessionmaker(engine, expire_on_commit=False)
