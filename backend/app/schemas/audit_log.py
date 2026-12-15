"""Request and response shapes for /audit-logs (api_contracts.md, Audit log)."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AuditEntryOut(BaseModel):
    """AuditEntry in api_contracts.md. details never holds PII or secrets (record() rule)."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    actor_id: int | None
    action: str
    target: str
    outcome: str
    details: dict[str, Any] | None
    prev_hash: str
    entry_hash: str


class AuditVerifyRequest(BaseModel):
    """Both ends optional and inclusive; no body or {} checks the whole chain."""
    model_config = ConfigDict(extra="forbid")

    from_id: int | None = Field(None, ge=1)
    to_id: int | None = Field(None, ge=1)

    @model_validator(mode="after")
    def _ordered(self):
        if self.from_id is not None and self.to_id is not None and self.from_id > self.to_id:
            raise ValueError("from_id must not be greater than to_id")
        return self


class AuditVerifyOut(BaseModel):
    valid: bool
    checked: int
    first_bad_id: int | None
    head_hash: str
