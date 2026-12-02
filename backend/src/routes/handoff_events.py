from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from src.enums import Role
from src.security import require
from src.services import handoff_ledger


class HandoffEventItem(BaseModel):
    id: int
    run_id: UUID
    dataset_id: UUID
    event_type: str
    input_revision: int
    active_checksum: str
    dataset_sha256: str
    capacity: int | None
    item_count: int
    basis_type: str
    basis_run_id: UUID | None
    basis_revision: int | None
    basis_reviewer: str | None
    actor: str | None
    created_at: datetime


router = APIRouter(prefix="/handoff-events", tags=["Handoff ledger"])


@router.get("", response_model=list[HandoffEventItem])
def readback(
    run_id: Annotated[UUID | None, Query()] = None,
    dataset_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(require(Role.REVIEWER)),
):
    return handoff_ledger.readback(run_id, dataset_id, limit, offset)
