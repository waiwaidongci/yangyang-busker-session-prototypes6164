from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.security import require
from src.schemas.withdrawals import WithdrawalInput, WithdrawalItem
from src.services import withdrawals


router = APIRouter(prefix="/withdrawals", tags=["Card withdrawals"])


@router.post("", response_model=WithdrawalItem, status_code=201)
def withdraw(
    data: WithdrawalInput,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=96)],
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"withdraw:{user['id']}", 20):
        raise Problem(429, "withdrawal_limited", "Withdrawal quota reached.")
    entry, _created = withdrawals.withdraw(data, user["id"], key)
    return entry


@router.get("/{withdrawal_id}", response_model=WithdrawalItem)
def detail(withdrawal_id: UUID, _user=Depends(require(Role.REVIEWER))):
    return withdrawals.detail(withdrawal_id)


@router.get("", response_model=list[WithdrawalItem])
def list_for_dataset(
    dataset_id: Annotated[UUID, Query()],
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(require(Role.REVIEWER)),
):
    return withdrawals.list_for_dataset(dataset_id, limit, offset)
