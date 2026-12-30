"""Fill PostgreSQL with the fake store's data: customers, orders, their logins and
the supervisor. The same data as db.py builds in SQLite (the lists are read from it).

    python seed.py        (or: dev seed, which runs the migrations first)

WARNING: it empties EVERY table first, conversations and approvals too, so the
database always starts from the same known state. For development only.
"""

from datetime import date, timedelta

from sqlalchemy import text

from auth import SUPERVISOR_EMAIL, SUPERVISOR_PASSWORD, hash_password
from database import Session, engine
from db import CUSTOMERS, ORDERS, USERS
from models import Base, Customer, Order, User


def seed():
    today = date.today()
    with Session.begin() as session:   # one transaction: all of it, or nothing
        # Empty every table and restart their id counters (1, 2, 3 ...).
        tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
        session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))

        session.add_all(Customer(id=id_, name=name, phone=phone)
                        for id_, name, phone in CUSTOMERS)
        session.flush()   # customers first: orders and users point to them

        # Dates are relative to today, so a delayed order always looks current.
        session.add_all(
            Order(id=id_, customer_id=customer_id, item=item, amount=amount, status=status,
                  order_date=today - timedelta(days=days_ago),
                  expected_delivery=None if days_until is None
                  else today + timedelta(days=days_until))
            for id_, customer_id, item, amount, status, days_ago, days_until in ORDERS)

        # Users get ids 1-5 in this order, then the supervisor 6 (same as in SQLite).
        session.add_all(User(email=email, password_hash=password_hash, role=role,
                             customer_id=customer_id)
                        for email, password_hash, role, customer_id in USERS)
        session.flush()
        # The supervisor's email and password live only in .env, never in the code.
        session.add(User(email=SUPERVISOR_EMAIL.lower(),
                         password_hash=hash_password(SUPERVISOR_PASSWORD),
                         role="supervisor", customer_id=None))
        session.flush()

        # Customers and orders were given their ids by hand, so their counters still
        # stand at 1: move them past the biggest id, or the next INSERT (a new customer
        # from register) would try id 1 again and fail.
        for table in ("customers", "orders"):
            session.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                f"(SELECT max(id) FROM {table}))"))


def show():
    with engine.connect() as connection:
        for table in ("customers", "orders", "users", "tickets", "conversations",
                      "messages", "approvals"):
            count = connection.execute(text(f"SELECT count(*) FROM {table}")).scalar()
            print(f"  {table:<14}{count}")


if __name__ == "__main__":
    seed()
    print("Seeded PostgreSQL:")
    show()
