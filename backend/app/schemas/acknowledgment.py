"""Request and response shapes for signing and verifying acknowledgments (ticket S-03).

A signing request carries ONLY the officer's password: the server rebuilds the payload from the
database, unlocks the officer's key with that password and signs (plan D3). The payload holds the
beneficiary by id only, so none of these bodies contains PII.
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class SignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Not stripped or trimmed: it must match the login password exactly. Never logged or audited.
    password: str = Field(min_length=1, max_length=128, repr=False)


class SigningPayloadOut(BaseModel):
    version: int
    payload: str  # canonical JSON the server would sign now (preview; changes nothing)


class AcknowledgmentOut(BaseModel):
    id: int
    distribution_id: int
    version: int
    supersedes_id: int | None
    payload: str
    payload_sha256: str
    signature: str
    certificate_serial: str
    signed_by: int
    correction_reason: str | None
    signed_at: datetime


class SignedDistributionOut(BaseModel):
    """Result of POST /distributions/{id}/sign."""
    distribution_id: int
    status: str
    signed_at: datetime
    acknowledgment: AcknowledgmentOut


class VerifyOut(BaseModel):
    acknowledgment_id: int
    signature_valid: bool
    payload_hash_match: bool
    certificate_status: str  # valid | revoked | expired | untrusted | invalid
    previous_version_linked: bool
