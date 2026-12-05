"""Request and response shapes for /donors.

Donor contact data is synthetic in this project (no real personal data), but it
is still validated: length limits from the model, and simple allow-list patterns.
"""
import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DonorType = Literal["individual", "organization"]
DonorStatus = Literal["active", "inactive"]

# Deliberately simple: one "@", no spaces, a dot in the domain. Enough to catch
# typos without pulling in an extra dependency.
EMAIL_PATTERN = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")
PHONE_PATTERN = re.compile(r"^\+?[0-9 ()-]{5,30}$")


def _clean_name(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("display_name must not be empty")
    return value


def _clean_email(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip().lower()
    if not EMAIL_PATTERN.match(value):
        raise ValueError("email is not a valid address")
    return value


def _clean_phone(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not PHONE_PATTERN.match(value):
        raise ValueError("phone may contain only digits, spaces, '+', '(', ')' and '-'")
    return value


class DonorCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    donor_type: DonorType
    display_name: str = Field(min_length=1, max_length=120)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=30)

    _name = field_validator("display_name")(_clean_name)
    _email = field_validator("email")(_clean_email)
    _phone = field_validator("phone")(_clean_phone)


class DonorUpdate(BaseModel):
    """Any of display_name, email, phone. email and phone may be set to null to
    clear them; display_name may not. donor_type and status are not editable."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=30)

    _email = field_validator("email")(_clean_email)
    _phone = field_validator("phone")(_clean_phone)

    @field_validator("display_name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        if v is None:
            raise ValueError("display_name cannot be null")
        return _clean_name(v)

    @model_validator(mode="after")
    def _not_empty(self):
        if not self.model_fields_set:
            raise ValueError("Send at least one of display_name, email, phone")
        return self


class DonorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    donor_type: DonorType
    display_name: str
    email: str | None
    phone: str | None
    status: DonorStatus
    created_at: datetime
    updated_at: datetime
