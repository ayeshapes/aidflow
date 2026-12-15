"""Request body shared by the deactivate routes (donors, suppliers, items): {"reason": "..."}.

The reason is required, trimmed and limited to 255 characters. It goes into the audit entry,
not into the row, so nothing is added to the database."""
from pydantic import BaseModel, ConfigDict, Field, field_validator


class DeactivateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=255)

    @field_validator("reason")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("reason must not be blank")
        return v
