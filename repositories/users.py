"""Accounts: who can log in."""

import sqlite3
from dataclasses import dataclass
from typing import Literal

from db import get_connection


@dataclass
class User:
    """Someone who can log in: a store customer, or the supervisor (customer_id None)."""
    id: int
    email: str
    password_hash: str
    role: Literal["customer", "supervisor"]
    customer_id: int | None


class AlreadyRegistered(Exception):
    """The email or phone already belongs to an account. args[0] says which."""


class UserRepository:
    """Reads accounts from the users table in store.db (built by db.py).

    Like the other repositories, the endpoints only talk to this class, so Block 3 can
    move users to Postgres by changing this class alone.
    """

    def get_by_email(self, email):
        """Return the user, or None if no account has this email (any letter case)."""
        connection = get_connection()
        row = connection.execute(
            "SELECT id, email, password_hash, role, customer_id FROM users WHERE email = ?",
            (email.strip(),),  # the column is COLLATE NOCASE, so case doesn't matter
        ).fetchone()
        connection.close()
        return User(**row) if row else None

    def create_customer(self, name, phone, email, password_hash):
        """Register someone new: a store customer AND their login, in ONE transaction.

        Both rows are written, or neither is. Without the transaction, a taken email
        would fail on the second insert and leave a customer with no account, holding
        on to that phone number forever.
        Raises AlreadyRegistered("email" or "phone") if either is taken.
        """
        connection = get_connection()
        try:
            with connection:  # BEGIN ... COMMIT, or ROLLBACK if anything inside raises
                customer_id = connection.execute(
                    "INSERT INTO customers (name, phone) VALUES (?, ?)", (name, phone),
                ).lastrowid
                user_id = connection.execute(
                    "INSERT INTO users (email, password_hash, role, customer_id)"
                    " VALUES (?, ?, 'customer', ?)",
                    (email, password_hash, customer_id),
                ).lastrowid
        except sqlite3.IntegrityError as error:  # a UNIQUE rule in the table said no
            taken = "phone" if "customers.phone" in str(error) else "email"
            raise AlreadyRegistered(taken) from error
        finally:
            connection.close()
        return User(id=user_id, email=email, password_hash=password_hash,
                    role="customer", customer_id=customer_id)

    def get(self, user_id):
        """Return the user with this id, or None (the token holds the id, not the email)."""
        connection = get_connection()
        row = connection.execute(
            "SELECT id, email, password_hash, role, customer_id FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        connection.close()
        return User(**row) if row else None


# One for the whole app: every request must see the same data.
users = UserRepository()
