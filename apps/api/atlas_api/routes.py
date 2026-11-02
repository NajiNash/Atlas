"""M02 HTTP contracts; authorization is always evaluated against PostgreSQL."""

from collections.abc import Iterator
from datetime import datetime
from typing import Annotated
from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from atlas_api.models import Membership, User, Workspace, now
from atlas_api.security import (
    authenticate,
    dummy_hash,
    establish_session,
    password_hasher,
    throttle,
    verify_password,
)

router = APIRouter()


def database(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine) as session:
        yield session


Database = Annotated[Session, Depends(database)]


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        try:
            return validate_email(value.strip(), check_deliverability=False).normalized.casefold()
        except EmailNotValidError as exc:
            raise ValueError("Enter a valid email address") from exc


class Registration(Credentials):
    @field_validator("password")
    @classmethod
    def strong_password(cls, value: str) -> str:
        if len(value) < 15 or len(set(value)) < 5:
            raise ValueError("Use 15–128 characters with at least five distinct characters")
        return value


class UserView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str


class WorkspaceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("Enter a workspace name")
        return value


class DeleteWorkspace(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation: str = Field(max_length=100)


class WorkspaceView(BaseModel):
    id: UUID
    name: str
    owner_id: UUID
    role: str
    created_at: datetime
    updated_at: datetime


def workspace_view(workspace: Workspace, role: str) -> WorkspaceView:
    return WorkspaceView(
        id=workspace.id,
        name=workspace.name,
        owner_id=workspace.owner_id,
        role=role,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


def accessible(db: Session, user: User, workspace_id: UUID) -> tuple[Workspace, str]:
    row = db.execute(
        select(Workspace, Membership.role)
        .join(Membership)
        .where(
            Workspace.id == workspace_id,
            Membership.user_id == user.id,
        )
    ).first()
    if row is None:
        raise HTTPException(404, "Workspace not found.")
    return row[0], row[1]


def require_owner(workspace: Workspace, user: User) -> None:
    if workspace.owner_id != user.id:
        raise HTTPException(403, "Only the owner can change this workspace.")


def auth_limits(db: Session, request: Request, email: str) -> None:
    # Never trust X-Forwarded-For from callers. The same-origin proxy shares an
    # address, so this deliberately generous cap supplements the account cap.
    address = request.client.host if request.client else "unknown"
    throttle(db, f"address:{address}", 100)
    throttle(db, f"account:{email}", 10)


@router.post("/auth/register", response_model=UserView, status_code=201)
def register(body: Registration, request: Request, response: Response, db: Database) -> User:
    auth_limits(db, request, body.email)
    user = User(email=body.email, password_hash=password_hasher.hash(body.password))
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Unable to register with those details.") from exc
    establish_session(db, user, request, response)
    return user


@router.post("/auth/login", response_model=UserView)
def login(body: Credentials, request: Request, response: Response, db: Database) -> User:
    auth_limits(db, request, body.email)
    user = db.scalar(select(User).where(User.email == body.email))
    valid = verify_password(user.password_hash if user else dummy_hash, body.password)
    if not valid or user is None:
        raise HTTPException(401, "Invalid email or password.")
    if password_hasher.check_needs_rehash(user.password_hash):
        user.password_hash = password_hasher.hash(body.password)
    establish_session(db, user, request, response)
    return user


@router.get("/auth/me", response_model=UserView)
def me(request: Request, db: Database) -> User:
    return authenticate(db, request)[0]


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Database) -> None:
    _, session = authenticate(db, request)
    session.revoked_at = now()
    db.commit()
    settings = request.app.state.settings
    response.delete_cookie(
        settings.cookie_name, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax"
    )


@router.get("/workspaces", response_model=list[WorkspaceView])
def list_workspaces(request: Request, db: Database) -> list[WorkspaceView]:
    user, _ = authenticate(db, request)
    rows = db.execute(
        select(Workspace, Membership.role)
        .join(Membership)
        .where(
            Membership.user_id == user.id,
        )
        .order_by(Workspace.created_at, Workspace.id)
    ).all()
    return [workspace_view(workspace, role) for workspace, role in rows]


@router.post("/workspaces", response_model=WorkspaceView, status_code=201)
def create_workspace(body: WorkspaceInput, request: Request, db: Database) -> WorkspaceView:
    user, _ = authenticate(db, request)
    workspace = Workspace(name=body.name, owner_id=user.id)
    db.add(workspace)
    db.flush()
    db.add(Membership(workspace_id=workspace.id, user_id=user.id, role="owner"))
    db.commit()
    return workspace_view(workspace, "owner")


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceView)
def get_workspace(workspace_id: UUID, request: Request, db: Database) -> WorkspaceView:
    user, _ = authenticate(db, request)
    workspace, role = accessible(db, user, workspace_id)
    return workspace_view(workspace, role)


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceView)
def update_workspace(
    workspace_id: UUID,
    body: WorkspaceInput,
    request: Request,
    db: Database,
) -> WorkspaceView:
    user, _ = authenticate(db, request)
    workspace, role = accessible(db, user, workspace_id)
    require_owner(workspace, user)
    workspace.name = body.name
    db.commit()
    return workspace_view(workspace, role)


@router.delete("/workspaces/{workspace_id}", status_code=204)
def delete_workspace(
    workspace_id: UUID,
    body: DeleteWorkspace,
    request: Request,
    db: Database,
) -> None:
    user, _ = authenticate(db, request)
    workspace, _ = accessible(db, user, workspace_id)
    require_owner(workspace, user)
    if body.confirmation != workspace.name:
        raise HTTPException(409, "Enter the workspace name to confirm deletion.")
    db.delete(workspace)
    db.commit()
