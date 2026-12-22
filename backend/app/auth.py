from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import Database
from app.models import User, Workspace
from app.telemetry import identify

router = APIRouter(prefix="/auth", tags=["auth"])
passwords = PasswordHash.recommended()
dummy_hash = passwords.hash("unused account password")
bearer = HTTPBearer(auto_error=False)
token_lifetime = timedelta(hours=1)


class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class AccessToken(BaseModel):
    access_token: str
    expires_in: int = int(token_lifetime.total_seconds())


class Profile(BaseModel):
    id: UUID
    email: EmailStr


def issue_token(user: User) -> AccessToken:
    identify(user_id=user.id)
    return AccessToken(
        access_token=jwt.encode(
            {"sub": str(user.id), "exp": datetime.now(timezone.utc) + token_lifetime},
            get_settings().auth_secret.get_secret_value(),
            algorithm="HS256",
        )
    )


def unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    database: Database,
) -> User:
    if credentials is None:
        raise unauthorized("Sign in required")
    try:
        claims = jwt.decode(
            credentials.credentials,
            get_settings().auth_secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )
        user_id = UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError) as exc:
        raise unauthorized("Invalid or expired session") from exc

    user = database.get(User, user_id)
    if user is None:
        raise unauthorized("Invalid or expired session")
    identify(user_id=user.id)
    return user


SignedInUser = Annotated[User, Depends(current_user)]


@router.post("/register", response_model=AccessToken, status_code=201)
def register(credentials: Credentials, database: Database) -> AccessToken:
    if not get_settings().themis_open_registration:
        raise HTTPException(status_code=403, detail="Account registration is closed")
    user = User(email=credentials.email.casefold(), password_hash=passwords.hash(credentials.password))
    try:
        database.add(user)
        database.flush()
        database.add(Workspace(name="Personal workspace", owner_id=user.id))
        database.commit()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise HTTPException(status_code=409, detail="An account already uses this email") from exc
    return issue_token(user)


@router.post("/login", response_model=AccessToken)
def login(credentials: Credentials, database: Database) -> AccessToken:
    user = database.scalar(select(User).where(User.email == credentials.email.casefold()))
    password_valid = passwords.verify(credentials.password, user.password_hash if user else dummy_hash)
    if user is None or not password_valid:
        raise unauthorized("Invalid email or password")
    return issue_token(user)


@router.get("/me", response_model=Profile)
def profile(user: SignedInUser) -> Profile:
    return Profile(id=user.id, email=user.email)
