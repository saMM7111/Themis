from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.auth import SignedInUser
from app.db import Database
from app.models import Workspace
from app.telemetry import identify

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


class WorkspaceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str


@router.get("", response_model=list[WorkspaceView])
def list_workspaces(user: SignedInUser, database: Database) -> list[Workspace]:
    statement = select(Workspace).where(Workspace.owner_id == user.id).order_by(Workspace.name)
    return list(database.scalars(statement))


@router.get("/{workspace_id}", response_model=WorkspaceView)
def get_workspace(workspace_id: UUID, user: SignedInUser, database: Database) -> Workspace:
    workspace = database.scalar(
        select(Workspace).where(Workspace.id == workspace_id, Workspace.owner_id == user.id)
    )
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    identify(workspace_id=workspace.id)
    return workspace
