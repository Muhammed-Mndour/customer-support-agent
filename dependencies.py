"""Who is calling: runs before an endpoint, and stops the request with 401 or 403."""

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

import auth
from repositories.users import User, users

# Reads "Authorization: Bearer <token>" from the request. It is also what makes Swagger
# show the Authorize button and a lock on every endpoint that uses get_current_user.
# auto_error=False: when the header is missing we answer 401 ourselves, like every other
# token problem, instead of FastAPI's own error.
bearer_scheme = HTTPBearer(auto_error=False)

NOT_AUTHENTICATED = "Not authenticated"


def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme)):
    """Runs before every protected endpoint: token -> user, or 401.

    An endpoint asks for it with `user: User = Depends(get_current_user)`.
    """
    def unauthorized():
        return HTTPException(status.HTTP_401_UNAUTHORIZED, NOT_AUTHENTICATED,
                             headers={"WWW-Authenticate": "Bearer"})

    if credentials is None:                                   # no Authorization header
        raise unauthorized()
    try:
        claims = auth.decode_access_token(credentials.credentials)
    except auth.InvalidToken:                                 # edited, expired, forged, junk
        raise unauthorized()
    # The token is valid for 30 minutes, but the account may be gone by then
    # (database reseeded, account closed), so load it fresh from the table.
    user = users.get(claims["user_id"])
    if user is None:
        raise unauthorized()
    return user


def require_supervisor(user: User = Depends(get_current_user)):
    """For supervisor-only endpoints. Runs get_current_user first, so:
    no or bad token -> 401 (who are you?); a customer -> 403 (we know you, but no)."""
    if user.role != "supervisor":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a supervisor can do this")
    return user


def require_customer(user: User = Depends(get_current_user)):
    """For endpoints where a customer talks to the agent. The supervisor has no store
    orders (customer_id is None), so it gets 403 here."""
    if user.role != "customer":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a customer can do this")
    return user
