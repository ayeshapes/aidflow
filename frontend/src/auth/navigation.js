// Pages a logged-in person may be offered. The menu (Layout) and the dashboard
// both read this list, so they cannot disagree. Each entry needs a capability
// from permissions.js, and the route in App.jsx uses the same one.
// Only add an entry once its page exists, or the link would lead to a 404.
import { hasCapability } from "./permissions.js";

export const NAV_ITEMS = Object.freeze([
  {
    to: "/users",
    label: "Users",
    title: "Manage users",
    description: "Create accounts, change roles, activate or deactivate users.",
    capability: "manage_users",
  },
  {
    to: "/donations",
    label: "Donations",
    title: "Donors and donations",
    description: "See donors and donations; admins also record and cancel them.",
    capability: "view_donations",
  },
  {
    to: "/suppliers",
    label: "Suppliers",
    title: "Suppliers",
    description: "See suppliers; the warehouse also adds them.",
    capability: "view_purchases",
  },
  {
    to: "/purchases",
    label: "Purchases",
    title: "Purchases and receipts",
    description: "See purchase orders and verify receipts; the warehouse also creates, orders, receives and attaches receipts.",
    capability: "view_purchases",
  },
  {
    to: "/inventory",
    label: "Inventory",
    title: "Inventory",
    description: "See stock and movement history; the warehouse also records adjustments.",
    capability: "view_inventory",
  },
  {
    to: "/beneficiaries",
    label: "Beneficiaries",
    title: "Beneficiaries",
    description: "See beneficiaries (field officers: only their own); admins and field officers also register them.",
    capability: "view_beneficiary",
  },
  {
    to: "/distributions",
    label: "Distributions",
    title: "Distributions",
    description: "Record goods given to beneficiaries, sign acknowledgments and verify signatures.",
    capability: "verify_distribution_signature",
  },
  {
    to: "/audit",
    label: "Audit log",
    title: "Audit log",
    description: "See who did what and check that the log has not been changed.",
    capability: "view_audit_log",
  },
  {
    to: "/certificates",
    label: "Certificates",
    title: "Certificates",
    description: "See officer signing certificates and their status.",
    capability: "view_certificates",
  },
  {
    to: "/backups",
    label: "Backups",
    title: "Backups",
    description: "Create encrypted backups, verify them and run a timed test restore.",
    capability: "manage_backups",
  },
]);

export function navItemsFor(user) {
  return NAV_ITEMS.filter((item) => hasCapability(user, item.capability));
}
