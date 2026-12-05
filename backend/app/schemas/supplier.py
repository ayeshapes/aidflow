"""Request and response shapes for /suppliers.

Supplier contact data is synthetic in this project, but it is still validated:
length limits from the model and a simple allow-list for the phone number.
`status` is never accepted from a client (extra="forbid").
"""
import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SupplierStatus = Literal["active", "inactive"]

PHONE_PATTERN = re.compile(r"^\+?[0-9 ()-]{5,30}$")


def _clean_name(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise ValueError("name must not be blank")
    return value


def _clean_optional(value: str | None) -> str | None:
    """Optional free text: trimmed; blank becomes null."""
    if value is None:
        return None
    value = value.strip()
    return value or None


def _clean_phone(value: str | None) -> str | None:
    value = _clean_optional(value)
    if value is not None and not PHONE_PATTERN.match(value):
        raise ValueError("contact_phone may contain only digits, spaces, '+', '(', ')' and '-'")
    return value


class SupplierCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    contact_name: str | None = Field(default=None, max_length=120)
    contact_phone: str | None = Field(default=None, max_length=30)
    address: str | None = Field(default=None, max_length=255)

    _name = field_validator("name")(_clean_name)
    _contact_name = field_validator("contact_name", "address")(_clean_optional)
    _phone = field_validator("contact_phone")(_clean_phone)


class SupplierUpdate(BaseModel):
    """Any of the create fields, at least one. The optional contact fields may be
    set to null to clear them; name may not."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    contact_name: str | None = Field(default=None, max_length=120)
    contact_phone: str | None = Field(default=None, max_length=30)
    address: str | None = Field(default=None, max_length=255)

    _name = field_validator("name")(_clean_name)
    _contact_name = field_validator("contact_name", "address")(_clean_optional)
    _phone = field_validator("contact_phone")(_clean_phone)

    @model_validator(mode="after")
    def _rules(self):
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null")
        return self


class SupplierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    contact_name: str | None
    contact_phone: str | None
    address: str | None
    status: SupplierStatus
    created_by: int
    created_at: datetime
    updated_at: datetime
