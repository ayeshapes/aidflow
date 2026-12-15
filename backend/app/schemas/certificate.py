"""Request and response shapes for /certificates (api_contracts.md, Certificates).

Public certificate data only; the table never holds a private key.
"""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

CertificateStatus = Literal["active", "revoked"]

# Allow-list of revocation reasons (RFC 5280 names). Must match
# services/pki.REVOCATION_REASONS; a test checks that.
RevocationReason = Literal[
    "unspecified",
    "key_compromise",
    "affiliation_changed",
    "superseded",
    "cessation_of_operation",
]


class CertificateRevoke(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: RevocationReason


class CertificateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    serial: str
    user_id: int
    subject_cn: str
    fingerprint_sha256: str
    status: CertificateStatus
    not_before: datetime
    not_after: datetime
    issued_at: datetime
    revoked_at: datetime | None
    revocation_reason: str | None
    certificate_pem: str
