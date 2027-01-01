"""Fill PostgreSQL with the fake store's data: customers, orders, their logins and
the supervisor. The data itself is the three lists below.

    python seed.py        (or: dev seed, which runs the migrations first)

WARNING: it empties every table first, conversations and approvals too, so the
database always starts from the same known state. For development only.
Only document_chunks is kept: it comes from docs/policies/, not from the lists below,
and filling it again costs requests to Gemini.
"""

from datetime import date, timedelta

from sqlalchemy import text

from auth import SUPERVISOR_EMAIL, SUPERVISOR_PASSWORD, hash_password
from database import Session, engine
from models import Base, Customer, Order, User

KEPT_TABLES = {"document_chunks"}

# --- The fake store's data ---------------------------------------------------------

CUSTOMERS = [
    (1, "Mohamed Ali", "01012345678"),
    (2, "Mona Ibrahim", "01098765432"),
    (3, "Mahmoud Saeed", "01123456789"),
    (4, "Yasmin Khaled", "01234567890"),
    (5, "Karim Mostafa", "01555123456"),
]

# (email, password_hash, role, customer_id): one login for each store customer above.
# Every password is the test password 12345678, stored only as an argon2 hash (pwdlib).
# The hashes differ because each has its own random salt.
# The supervisor isn't here: it's staff, and its email and password come from .env.
USERS = [
    ("mohamed@example.com",
     "$argon2id$v=19$m=65536,t=3,p=4$vAx1gScYUI/OWEt6e9lGEA$uSRrY4H/cl22rb3oZpb5xnT04/W0f//rwyuMD9AjZ24",
     "customer", 1),
    ("mona@example.com",
     "$argon2id$v=19$m=65536,t=3,p=4$IZDkidieLv1kO/nYEv8Dww$1iUvR3rzoxIOmQrQZYEMDcIwNAUNIWzZUQQ0/TGXAXE",
     "customer", 2),
    ("mahmoud@example.com",
     "$argon2id$v=19$m=65536,t=3,p=4$m5i3Y5QPhVRFDWLwxIYiew$bcckJeGn/ubUQQTOrUsRjrhQdx0AM7SNtw252E50Gfk",
     "customer", 3),
    ("yasmin@example.com",
     "$argon2id$v=19$m=65536,t=3,p=4$sSHytlMeMRMenQxMVvJOAA$7Omv7cpqDpDCGbw+9HJKh2CHe4IuI87+neNGTAI7Mn4",
     "customer", 4),
    ("karim@example.com",
     "$argon2id$v=19$m=65536,t=3,p=4$a41u6vLOQnMiHnD/9fLoMg$MX9Xw6s0Un2HlIlUTwROFLDz+HlOIzH7dIpfeW/W140",
     "customer", 5),
]

# (id, customer_id, item, amount, status, days_ago_ordered, days_until_delivery)
# Dates are relative to today, so a delayed order always looks current.
ORDERS = [
    (1001, 1, "Wireless Earbuds", 850, "delivered", 30, -24),
    (1002, 2, "Bed Sheets", 450, "delivered", 25, -19),
    (1003, 4, "Coffee Maker", 1800, "delivered", 20, -14),
    (1004, 1, "Desk Lamp", 650, "delayed", 12, 3),
    (1005, 2, "Air Fryer", 2400, "delayed", 10, 4),
    (1006, 4, "Laptop Stand", 400, "delayed", 9, 5),
    (1007, 3, "Running Shoes", 1200, "shipped", 5, 2),
    (1008, 5, "Smart Watch", 3200, "shipped", 4, 3),
    (1009, 3, "Backpack", 350, "cancelled", 15, None),
    (1010, 5, "USB Cable", 120, "cancelled", 14, None),
]



def seed():
    today = date.today()
    with Session.begin() as session:   # one transaction: all of it, or nothing
        # Empty every table (except KEPT_TABLES) and restart their id counters (1, 2, 3 ...).
        tables = ", ".join(table.name for table in Base.metadata.sorted_tables
                           if table.name not in KEPT_TABLES)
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
                      "messages", "approvals", "document_chunks"):
            count = connection.execute(text(f"SELECT count(*) FROM {table}")).scalar()
            print(f"  {table:<17}{count}")


if __name__ == "__main__":
    seed()
    print("Seeded PostgreSQL:")
    show()
