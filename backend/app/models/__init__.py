"""Import every model here so Base.metadata (used by Alembic and tests) sees them."""
from app.models.acknowledgment import Acknowledgment
from app.models.audit_log import AuditLog
from app.models.backup import Backup
from app.models.beneficiary import Beneficiary
from app.models.certificate import Certificate
from app.models.distribution import Distribution
from app.models.distribution_item import DistributionItem
from app.models.donation import Donation
from app.models.donor import Donor
from app.models.inventory_item import InventoryItem
from app.models.purchase import Purchase
from app.models.purchase_item import PurchaseItem
from app.models.receipt import Receipt
from app.models.stock_movement import StockMovement
from app.models.supplier import Supplier
from app.models.token_denylist import TokenDenylist
from app.models.user import Role, User

__all__ = [
    "Acknowledgment",
    "AuditLog",
    "Backup",
    "Beneficiary",
    "Certificate",
    "Distribution",
    "DistributionItem",
    "Donation",
    "Donor",
    "InventoryItem",
    "Purchase",
    "PurchaseItem",
    "Receipt",
    "Role",
    "StockMovement",
    "Supplier",
    "TokenDenylist",
    "User",
]
