"""Certificates (api_contracts.md, Certificates; tickets W-03, D14).

Read needs view_certificates (field officers: own certificates only, others get
404 per D8); revoke needs revoke_certificates. There is no DELETE: certificates
are revoked, never removed. Issuing over the API (POST /certificates) and
cert-login wait for capability decision Q6/Q2; until then officer certificates
are issued with scripts/generate_certificates.sh and recorded with
`python -m app.pki_admin register`.
"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.permissions import require_capability
from app.db.session import get_db
from app.models import User
from app.schemas.certificate import CertificateOut, CertificateRevoke
from app.schemas.pagination import Page
from app.services import audit
from app.services import certificates as svc
from app.services.pagination import PageParams, paginate

can_view = require_capability("view_certificates")
can_revoke = require_capability("revoke_certificates")

router = APIRouter(prefix="/certificates", tags=["certificates"])


@router.get("", response_model=Page[CertificateOut])
def list_certificates(
    params: PageParams = Depends(),
    user_id: int | None = Query(None, ge=1),
    status: Literal["active", "revoked"] | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(can_view),
):
    return paginate(db, svc.certificates_query(user, user_id, status), params.page, params.page_size)


@router.get("/{serial}", response_model=CertificateOut)
def get_one(serial: str, db: Session = Depends(get_db), user: User = Depends(can_view)):
    return svc.get_visible_or_404(db, serial, user)


@router.post("/{serial}/revoke", response_model=CertificateOut)
def revoke(
    serial: str, body: CertificateRevoke,
    db: Session = Depends(get_db), actor: User = Depends(can_revoke),
):
    cert = svc.revoke_certificate(db, serial, body.reason, actor)
    audit.record(db, "certificate_revoke", actor_id=actor.id, target=f"certificate:{cert.serial}",
                 details={"reason": body.reason, "user_id": cert.user_id})
    return cert
