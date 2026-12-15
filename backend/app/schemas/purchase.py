"""Request and response shapes for /purchases.

total_amount is computed on the server from the lines (quantity x unit_price).
It is not a field of any request model, and extra="forbid" refuses it with 422,
so a client value can never be stored.

Money follows decision D12: unit_price crosses the API as a decimal STRING such
as "12.50"; JSON numbers are refused. Here 0 is allowed (donated or free lines).
"""
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import (
    BaseModel, ConfigDict, Field, StrictInt, field_serializer, field_validator, model_validator,
)

PurchaseStatus = Literal["draft", "ordered", "received", "cancelled"]

# Up to 10 digits before the point and 2 after: exactly what NUMERIC(12,2) holds.
PRICE_PATTERN = re.compile(r"^\d{1,10}(\.\d{1,2})?$")
# Letters, digits, '-', '_', '/' and '.', starting with a letter or digit.
REFERENCE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9./_-]{0,39}$")
MAX_LINES = 100


def parse_price(value):
    if not isinstance(value, str):
        raise ValueError('unit_price must be a decimal string such as "12.50", not a number')
    if not PRICE_PATTERN.match(value):
        raise ValueError("unit_price must be 0 or more with at most 2 decimal places")
    return Decimal(value)


class PurchaseLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_id: StrictInt = Field(gt=0)
    quantity: StrictInt = Field(gt=0, le=2_147_483_647)
    unit_price: Decimal

    _price = field_validator("unit_price", mode="before")(parse_price)


def _unique_lines(lines: list[PurchaseLineIn] | None):
    if lines is not None:
        ids = [line.item_id for line in lines]
        if len(ids) != len(set(ids)):
            raise ValueError("each item_id may appear only once")
    return lines


class PurchaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supplier_id: StrictInt = Field(gt=0)
    reference_no: str = Field(min_length=1, max_length=40)
    ordered_on: date | None = None
    # Optional link to the donation that paid for it; it must exist and must not be void.
    donation_id: StrictInt | None = Field(default=None, gt=0)
    items: list[PurchaseLineIn] = Field(min_length=1, max_length=MAX_LINES)

    _items = field_validator("items")(_unique_lines)

    @field_validator("reference_no")
    @classmethod
    def _reference(cls, v: str) -> str:
        v = v.strip()
        if not REFERENCE_PATTERN.match(v):
            raise ValueError("reference_no may contain only letters, digits, '.', '/', '_' and '-'")
        return v


class PurchaseUpdate(BaseModel):
    """Any of ordered_on (may be null to clear) and items (replaces every line;
    at least one line). Only a draft purchase can be changed."""

    model_config = ConfigDict(extra="forbid")

    ordered_on: date | None = None
    items: list[PurchaseLineIn] | None = Field(default=None, min_length=1, max_length=MAX_LINES)

    _items = field_validator("items")(_unique_lines)

    @model_validator(mode="after")
    def _rules(self):
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        if "items" in self.model_fields_set and self.items is None:
            raise ValueError("items cannot be null")
        return self


class PurchaseCancel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=255)

    @field_validator("reason")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("reason must not be blank")
        return v


class PurchaseLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    item_id: int
    quantity: int
    unit_price: Decimal

    @field_serializer("unit_price")
    def _two_places(self, v: Decimal) -> str:
        return f"{v:.2f}"


class PurchaseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    supplier_id: int
    donation_id: int | None
    reference_no: str
    status: PurchaseStatus
    total_amount: Decimal
    ordered_on: date | None
    received_at: datetime | None
    received_by: int | None
    items: list[PurchaseLineOut]
    created_by: int
    created_at: datetime
    updated_at: datetime

    @field_serializer("total_amount")
    def _two_places(self, v: Decimal) -> str:
        return f"{v:.2f}"
