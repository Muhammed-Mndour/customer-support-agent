"""Accounts: who can log in."""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

import models
from database import Session


@dataclass
class User:
    """Someone who can log in: a store customer, or the supervisor (customer_id None).

    A plain copy of the row, not the SQLAlchemy object: the rest of the app gets
    data, not something tied to a database session.
    """
    id: int
    email: str
    password_hash: str
    role: Literal["customer", "supervisor"]
    customer_id: int | None


class AlreadyRegistered(Exception):
    """The email or phone already belongs to an account. args[0] says which."""


def _to_user(row):
    if row is None:
        return None
    return User(id=row.id, email=row.email, password_hash=row.password_hash,
                role=row.role, customer_id=row.customer_id)


class UserRepository:
    """Reads and writes accounts in the users table (PostgreSQL).

    The endpoints only talk to this class, so moving users from SQLite to Postgres
    changed this file alone.
    """

    def get_by_email(self, email):
        """Return the user, or None if no account has this email (any letter case)."""
        with Session() as session:
            # lower() on both sides; the unique index uq_users_email_lower is on
            # lower(email), so this lookup uses it and "Mona@" == "mona@".
            row = session.scalar(select(models.User).where(
                func.lower(models.User.email) == email.strip().lower()))
        return _to_user(row)

    def create_customer(self, name, phone, email, password_hash):
        """Register someone new: a store customer AND their login, in ONE transaction.

        Both rows are written, or neither is. Without the transaction, a taken email
        would fail on the second insert and leave a customer with no account, holding
        on to that phone number forever.
        Raises AlreadyRegistered("email" or "phone") if either is taken.
        """
        try:
            with Session.begin() as session:  # COMMIT at the end, ROLLBACK if anything raises
                customer = models.Customer(name=name, phone=phone)
                session.add(customer)
                session.flush()  # INSERT now, so Postgres gives the customer its id
                user = models.User(email=email, password_hash=password_hash,
                                   role="customer", customer_id=customer.id)
                session.add(user)
                session.flush()
                created = _to_user(user)
        except IntegrityError as error:  # a UNIQUE rule in the table said no
            # Postgres names the rule that refused the row.
            constraint = getattr(error.orig.diag, "constraint_name", "") or ""
            taken = "phone" if constraint == "uq_customers_phone" else "email"
            raise AlreadyRegistered(taken) from error
        return created

    def get(self, user_id):
        """Return the user with this id, or None (the token holds the id, not the email)."""
        with Session() as session:
            return _to_user(session.get(models.User, user_id))


# One for the whole app: every request must see the same data.
users = UserRepository()
