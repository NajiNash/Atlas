"""Password, session and shared authentication throttling primitives."""

import hashlib
import secrets
from datetime import timedelta

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from atlas_api.models import AuthRateLimit, AuthSession, User, now

password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=1, type=Type.ID)
dummy_hash = password_hasher.hash(secrets.token_urlsafe(32))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def verify_password(encoded: str, password: str) -> bool:
    try:
        return password_hasher.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False


def throttle(db: Session, key: str, limit: int) -> None:
    """Count attempts atomically across API workers, before expensive hashing."""
    timestamp = now()
    key = digest(key)
    statement = insert(AuthRateLimit).values(key=key, window_start=timestamp, attempts=1)
    statement = statement.on_conflict_do_update(
        index_elements=[AuthRateLimit.key],
        set_={
            "attempts": AuthRateLimit.attempts + 1,
        },
    )
    # Serialize the window reset and increment for a given counter.
    db.execute(statement)
    counter = db.get(AuthRateLimit, key, with_for_update=True)
    if counter.window_start < timestamp - timedelta(minutes=15):
        counter.window_start = timestamp
        counter.attempts = 1
    blocked = counter.attempts > limit
    db.commit()
    if blocked:
        raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")


def authenticate(db: Session, request: Request, *, lock: bool = False) -> tuple[User, AuthSession]:
    token = request.cookies.get(request.app.state.settings.cookie_name, "")
    if not token or len(token) > 128:
        raise HTTPException(401, "Please log in to continue.")
    query = select(AuthSession).where(
        AuthSession.token_digest == digest(token),
        AuthSession.revoked_at.is_(None),
        AuthSession.expires_at > now(),
    )
    session = db.scalar(query.with_for_update(read=True) if lock else query)
    if session is None:
        raise HTTPException(401, "Please log in to continue.")
    user = db.get(User, session.user_id)
    if user is None:
        raise HTTPException(401, "Please log in to continue.")
    return user, session


def establish_session(db: Session, user: User, request: Request, response: Response) -> None:
    settings = request.app.state.settings
    # Reauthentication replaces the current browser session, preventing fixation.
    previous = request.cookies.get(settings.cookie_name)
    if previous:
        old = db.scalar(select(AuthSession).where(AuthSession.token_digest == digest(previous)))
        if old:
            old.revoked_at = now()
    token = secrets.token_urlsafe(32)
    expires = now() + timedelta(hours=settings.session_hours)
    db.add(AuthSession(user_id=user.id, token_digest=digest(token), expires_at=expires))
    db.commit()
    response.set_cookie(
        settings.cookie_name,
        token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
        max_age=settings.session_hours * 3600,
        expires=expires,
    )
