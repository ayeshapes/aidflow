"""Request and response shapes for /inventory (stock ledger).

There is deliberately no field that sets quantity_on_hand: stock changes only
through services/stock.apply_movement (AGENTS.md sections 9, 10). An adjustment
says which way and by how much; the server picks the movement reason
(adjustment_count) and extra="forbid" refuses anything else with 422.
"""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

MovementType = Literal["IN", "OUT"]
MovementReason = Literal[
    "purchase_receipt",
    "donation_receipt",
    "distribution",
    "distribution_correction",
    "adjustment_count",
    "adjustment_damage",
]


class AdjustmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: StrictInt = Field(gt=0)
    direction: Literal["in", "out"]
    quantity: StrictInt = Field(gt=0, le=2_147_483_647)
    # The written reason for the adjustment; stored in stock_movements.note.
    note: str = Field(min_length=1, max_length=255)

    @field_validator("note")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("note must not be blank")
        return v


class DonationReceiptCreate(BaseModel):
    """Goods of an in-kind donation arriving in the warehouse (movement reason
    donation_receipt, IN, reference_id = the donation). One call per item."""

    model_config = ConfigDict(extra="forbid")

    donation_id: StrictInt = Field(gt=0)
    item_id: StrictInt = Field(gt=0)
    quantity: StrictInt = Field(gt=0, le=2_147_483_647)
    note: str | None = Field(default=None, max_length=255)

    @field_validator("note")
    @classmethod
    def _blank_is_none(cls, v: str | None) -> str | None:
        v = v.strip() if v is not None else None
        return v or None


class DamageCreate(BaseModel):
    """Stock written off as damaged or spoiled (reason adjustment_damage, always OUT).
    The written note is required, like for any adjustment."""

    model_config = ConfigDict(extra="forbid")

    item_id: StrictInt = Field(gt=0)
    quantity: StrictInt = Field(gt=0, le=2_147_483_647)
    note: str = Field(min_length=1, max_length=255)

    @field_validator("note")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("note must not be blank")
        return v


class MovementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    item_id: int
    movement_type: MovementType
    quantity: int
    reason: MovementReason
    reference_id: int | None
    note: str | None
    user_id: int
    created_at: datetime
