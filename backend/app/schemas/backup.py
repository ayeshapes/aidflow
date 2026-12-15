from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class BackupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    sha256: str | None
    size_bytes: int | None
    key_version: str
    status: str
    error: str | None
    created_by: int
    created_at: datetime
    completed_at: datetime | None


class RestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: str = Field(min_length=1, max_length=100)
