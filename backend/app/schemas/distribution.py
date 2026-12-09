"""Request and response shapes for /distributions (ticket S-02).

A distribution names a beneficiary by id only; no beneficiary PII ever appears
in these bodies. `officer_id`, `status` and timestamps never come from a
client (extra="forbid"): the server sets the officer to the caller.
"""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

DistributionStatus = Literal["draft", "completed", "signed", "cancelled"]
MAX_LINES = 50
MAX_QUANTITY = 2_147_483_647  # PostgreSQL INTEGER


class DistributionLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: StrictInt = Field(gt=0)
    quantity: StrictInt = Field(gt=0, le=MAX_QUANTITY)


def _unique_lines(lines: list[DistributionLineIn]) -> list[DistributionLineIn]:
    ids = [line.item_id for line in lines]
    if len(ids) != len(set(ids)):
        raise ValueError("each item_id may appear only once")
    return lines


class DistributionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    beneficiary_id: StrictInt = Field(gt=0)
    items: list[DistributionLineIn] = Field(min_length=1, max_length=MAX_LINES)

    _items = field_validator("items")(_unique_lines)


class DistributionUpdate(BaseModel):
    """Replaces every line of a draft. The beneficiary cannot be changed:
    cancel the draft and create a new one instead."""

    model_config = ConfigDict(extra="forbid")

    items: list[DistributionLineIn] = Field(min_length=1, max_length=MAX_LINES)

    _items = field_validator("items")(_unique_lines)


class DistributionCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=255)

    @field_validator("reason")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("reason must not be blank")
        return v


class DistributionLineOut(BaseModel):
    item_id: int
    quantity: int


class DistributionOut(BaseModel):
    """The `Distribution` body from api_contracts.md (plus completed_at and
    cancel_reason from migration 0004). Lines are sorted by item_id."""

    id: int
    beneficiary_id: int
    officer_id: int
    status: DistributionStatus
    items: list[DistributionLineOut]
    created_at: datetime
    completed_at: datetime | None
    signed_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
