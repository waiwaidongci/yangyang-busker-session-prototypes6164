from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class WithdrawalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: UUID
    card_ids: list[str] = Field(min_length=1, max_length=5000)


class WithdrawalItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    dataset_id: UUID
    revision: int
    withdrawn_card_ids: list[str]
    added_card_ids: list[str]
    remaining_row_count: int
    checksum: str
    card_fingerprint: str
    request_key: str | None
    created_at: datetime
