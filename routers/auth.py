"""Register, login, and who am I."""

from fastapi import APIRouter, Depends, HTTPException, status

from dependencies import get_current_user
from repositories.users import AlreadyRegistered, User
from schemas import LoginIn, RegisterIn, TokenOut, UserOut
from services import auth as auth_service

router = APIRouter(prefix="/api/v1/auth")

LOGIN_FAILED = "Invalid email or password"  # one message for every failure


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=UserOut)
def register(body: RegisterIn):
    """Open a store account: a new customer with no orders yet, who can log in at once.
    Returns the account only; the customer then logs in to get a token."""
    try:
        user = auth_service.register(body.name, body.phone, body.email, body.password)
    except AlreadyRegistered as taken:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{taken.args[0].capitalize()} already registered")
    return UserOut(id=user.id, email=user.email, role=user.role, customer_id=user.customer_id)


@router.post("/login", response_model=TokenOut)
def login(credentials: LoginIn):
    """Check the email and password once, and hand back a token for the next requests."""
    try:
        token = auth_service.login(credentials.email, credentials.password)
    except auth_service.InvalidCredentials:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, LOGIN_FAILED,
                            headers={"WWW-Authenticate": "Bearer"})
    return TokenOut(access_token=token)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    """Who owns this token. Apps call it on start: 200 -> logged in, 401 -> show login."""
    return UserOut(id=user.id, email=user.email, role=user.role, customer_id=user.customer_id)
