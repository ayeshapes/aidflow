"""Request and response shapes for /items (the inventory item catalogue).

quantity_on_hand is changed ONLY by services/stock.apply_movement (AGENTS.md
section 9). It is not a field of ItemCreate or ItemUpdate, and extra="forbid"
turns any attempt to send it into 422. Quantities are strict integers: "5" and
5.0 are refused.
"""
import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

ItemStatus = Literal["active", "inactive"]

# Letters, digits, '-', '_' and '.', starting with a letter or digit.
SKU_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


class ItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    unit: str = Field(min_length=1, max_length=20)
    reorder_level: StrictInt = Field(default=0, ge=0, le=2_147_483_647)

    _text = field_validator("name", "unit")(_clean_text)

    @field_validator("sku")
    @classmethod
    def _sku(cls, v: str) -> str:
        v = v.strip().upper()
        if not SKU_PATTERN.match(v):
            raise ValueError("sku may contain only letters, digits, '.', '_' and '-'")
        return v


class ItemUpdate(BaseModel):
    """Any of name, unit, reorder_level (at least one, none may be null).
    sku, status and quantity_on_hand cannot be edited here."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    unit: str | None = Field(default=None, min_length=1, max_length=20)
    reorder_level: StrictInt | None = Field(default=None, ge=0, le=2_147_483_647)

    _text = field_validator("name", "unit")(_clean_text)

    @model_validator(mode="after")
    def _rules(self):
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sku: str
    name: str
    unit: str
    quantity_on_hand: int
    reorder_level: int
    status: ItemStatus
    created_at: datetime
    updated_at: datetime
