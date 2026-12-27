"""Opening an account and logging in."""

import auth
from repositories.users import AlreadyRegistered, users


class InvalidCredentials(Exception):
    """Wrong password or unknown email. The caller isn't told which, on purpose."""


def register(name, phone, email, password):
    """Create a store customer with a login, and return the user.

    Raises AlreadyRegistered("email" or "phone") if either is taken.
    """
    email = email.lower()
    if users.get_by_email(email) is not None:
        raise AlreadyRegistered("email")
    # Hash before opening the transaction: it's slow on purpose, and the database
    # shouldn't wait on it.
    password_hash = auth.hash_password(password)
    # This can raise AlreadyRegistered too: for the phone, or for the email if someone
    # registered it a moment ago.
    return users.create_customer(name, phone, email, password_hash)


def login(email, password):
    """Return a token for this account, or raise InvalidCredentials."""
    user = users.get_by_email(email)
    # Always run the (slow, on purpose) password check, even for an unknown email, so
    # the reply takes the same time and doesn't reveal which emails have an account.
    password_hash = user.password_hash if user else auth.DUMMY_PASSWORD_HASH
    password_ok = auth.verify_password(password, password_hash)
    if user is None or not password_ok:
        raise InvalidCredentials()
    return auth.create_access_token(user.id, user.role)
