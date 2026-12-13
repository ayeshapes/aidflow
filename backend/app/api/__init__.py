"""All routers are mounted here under the /api prefix."""
from fastapi import APIRouter

from app.api import (
    acknowledgments, audit_logs, auth, backups, beneficiaries, certificates, distributions, donations, donors, health, inventory, items,
    purchases, receipts, suppliers, users,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(donors.router)
api_router.include_router(donations.router)
api_router.include_router(suppliers.router)
api_router.include_router(items.router)
api_router.include_router(purchases.router)
api_router.include_router(receipts.router)
api_router.include_router(inventory.router)
api_router.include_router(certificates.router)
api_router.include_router(beneficiaries.router)
api_router.include_router(distributions.router)
api_router.include_router(acknowledgments.router)
api_router.include_router(audit_logs.router)
api_router.include_router(backups.router)
