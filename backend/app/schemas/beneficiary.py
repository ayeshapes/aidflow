"""Request and response shapes for /beneficiaries (ticket S-01).

All beneficiary data in this project is SYNTHETIC. Even so, PII fields are
validated with length limits and allow-lists, encrypted before they reach the
database (services/beneficiaries.py), and redacted by role on the way out.
`status`, `registered_by` and timestamps never come from a client
(extra="forbid").
"""
import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

BeneficiaryStatus = Literal["active", "inactive"]

PHONE_PATTERN = re.compile(r"^\+?[0-9 ()-]{5,30}$")
# National id (e.g. a CNIC "12345-1234567-1"): digits and dashes only.
NATIONAL_ID_PATTERN = re.compile(r"^[0-9-]{5,20}$")
# Region is not PII and is used for filtering: letters, digits, spaces, - . ' ,
REGION_PATTERN = re.compile(r"^[\w .,'-]{1,60}$")


def _required_text(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


def _optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


class BeneficiaryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=1, max_length=120)
    national_id: str | None = Field(default=None, max_length=20)
    phone: str | None = Field(default=None, max_length=30)
    address: str | None = Field(default=None, max_length=255)
    household_size: int = Field(ge=1, le=50)
    region: str = Field(min_length=1, max_length=60)
    # Admin only. For a field officer the server replaces it with the caller.
    assigned_officer_id: int | None = Field(default=None, ge=1)

    _full_name = field_validator("full_name")(_required_text)
    _address = field_validator("address")(_optional_text)

    @field_validator("national_id")
    @classmethod
    def _national_id(cls, v: str | None) -> str | None:
        v = _optional_text(v)
        if v is not None and not NATIONAL_ID_PATTERN.match(v):
            raise ValueError("national_id may contain only digits and '-'")
        return v

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        v = _optional_text(v)
        if v is not None and not PHONE_PATTERN.match(v):
            raise ValueError("phone may contain only digits, spaces, '+', '(', ')' and '-'")
        return v

    @field_validator("region")
    @classmethod
    def _region(cls, v: str) -> str:
        v = _required_text(v)
        if not REGION_PATTERN.match(v):
            raise ValueError("region may contain only letters, digits, spaces and . , ' -")
        return v


class BeneficiaryUpdate(BaseModel):
    """PATCH body: send only what changes (at least one field). national_id, phone and
    address may be set to null to clear them; the other three cannot be null.
    The assigned officer is changed with /assign, never here (extra="forbid")."""

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    national_id: str | None = Field(default=None, max_length=20)
    phone: str | None = Field(default=None, max_length=30)
    address: str | None = Field(default=None, max_length=255)
    household_size: int | None = Field(default=None, ge=1, le=50)
    region: str | None = Field(default=None, min_length=1, max_length=60)

    @field_validator("full_name")
    @classmethod
    def _full_name(cls, v: str | None) -> str | None:
        return None if v is None else _required_text(v)

    @field_validator("address")
    @classmethod
    def _address(cls, v: str | None) -> str | None:
        return _optional_text(v)

    @field_validator("national_id")
    @classmethod
    def _national_id(cls, v: str | None) -> str | None:
        v = _optional_text(v)
        if v is not None and not NATIONAL_ID_PATTERN.match(v):
            raise ValueError("national_id may contain only digits and '-'")
        return v

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        v = _optional_text(v)
        if v is not None and not PHONE_PATTERN.match(v):
            raise ValueError("phone may contain only digits, spaces, '+', '(', ')' and '-'")
        return v

    @field_validator("region")
    @classmethod
    def _region(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = _required_text(v)
        if not REGION_PATTERN.match(v):
            raise ValueError("region may contain only letters, digits, spaces and . , ' -")
        return v

    @model_validator(mode="after")
    def _at_least_one_and_no_null_required(self):
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        for name in ("full_name", "household_size", "region"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class BeneficiaryAssign(BaseModel):
    model_config = ConfigDict(extra="forbid")

    officer_id: int = Field(ge=1)


class BeneficiaryOut(BaseModel):
    """The `Beneficiary` body from api_contracts.md.

    PII fields hold what the caller's role may see (BENEFICIARY_PII): the value
    (field officer), a masked value (admin) or null (auditor). They are filled
    from a redacted dict, never straight from the ORM row, whose columns hold
    only ciphertext.
    """

    id: int
    full_name: str | None = None
    national_id: str | None = None
    phone: str | None = None
    address: str | None = None
    household_size: int
    region: str
    status: BeneficiaryStatus
    assigned_officer_id: int | None
    registered_by: int
    created_at: datetime
