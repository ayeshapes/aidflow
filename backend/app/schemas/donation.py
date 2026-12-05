"""Request and response shapes for /donations.

Money (decision D12 in documentation/api_contracts.md): `amount` crosses the
API as a decimal STRING such as "1250.00". JSON numbers are refused with 422 so a
float can never be rounded on the way in. It must be greater than 0, have at
most 2 decimal places and fit NUMERIC(12,2).
"""
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

DonationType = Literal["cash", "in_kind"]
DonationStatus = Literal["recorded", "void"]

# Up to 10 digits before the point and 2 after: exactly what NUMERIC(12,2) holds.
AMOUNT_PATTERN = re.compile(r"^\d{1,10}(\.\d{1,2})?$")


def parse_amount(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError('amount must be a decimal string such as "1250.00", not a number')
    if not AMOUNT_PATTERN.match(value):
        raise ValueError("amount must be a positive number with at most 2 decimal places")
    amount = Decimal(value)
    if amount <= 0:
        raise ValueError("amount must be greater than 0")
    return amount


class DonationCreate(BaseModel):
    """cash needs amount; in_kind needs description and no amount (the model's
    ck_donations_amount CHECK says the same, this gives a clean 422 first)."""

    model_config = ConfigDict(extra="forbid")

    donor_id: int = Field(gt=0)
    donation_type: DonationType
    amount: Decimal | None = None
    description: str | None = Field(default=None, min_length=1, max_length=500)
    received_on: date

    _amount = field_validator("amount", mode="before")(parse_amount)

    @field_validator("description")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            raise ValueError("description must not be blank")
        return v

    @model_validator(mode="after")
    def _type_rules(self):
        if self.donation_type == "cash" and self.amount is None:
            raise ValueError("a cash donation needs an amount")
        if self.donation_type == "in_kind":
            if self.amount is not None:
                raise ValueError("an in_kind donation has no amount")
            if self.description is None:
                raise ValueError("an in_kind donation needs a description")
        return self


class DonationNotesUpdate(BaseModel):
    """PATCH is notes only: the free-text `description`. Amount, donor, type,
    date and status cannot be edited (extra="forbid" turns them into 422)."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=500)

    @field_validator("description")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("description must not be blank")
        return v


class DonationCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=255)

    @field_validator("reason")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("reason must not be blank")
        return v


class DonationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    donor_id: int
    donation_type: DonationType
    amount: Decimal | None
    currency: str
    description: str | None
    received_on: date
    status: DonationStatus
    void_reason: str | None
    created_by: int
    created_at: datetime
    updated_at: datetime

    @field_serializer("amount")
    def _two_places(self, v: Decimal | None) -> str | None:
        return None if v is None else f"{v:.2f}"
