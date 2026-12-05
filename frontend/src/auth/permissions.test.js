import { describe, expect, it } from "vitest";
import { PERMISSIONS, ROLES, hasCapability } from "./permissions.js";

const as = (role) => ({ id: 1, username: "x", role });

describe("hasCapability", () => {
  it("allows a role that holds the capability", () => {
    expect(hasCapability(as("admin"), "manage_users")).toBe(true);
    expect(hasCapability(as("auditor"), "view_audit_log")).toBe(true);
  });

  it("denies a role that does not", () => {
    for (const role of ["warehouse", "field", "auditor"]) {
      expect(hasCapability(as(role), "manage_users")).toBe(false);
    }
  });

  it("denies when there is no user", () => {
    expect(hasCapability(null, "manage_users")).toBe(false);
  });

  it("denies an unrecognised role", () => {
    expect(hasCapability(as("superuser"), "manage_users")).toBe(false);
  });

  it("throws on an unknown capability, including inherited object keys", () => {
    expect(() => hasCapability(as("admin"), "manage_user")).toThrow(/Unknown capability/);
    expect(() => hasCapability(as("admin"), "constructor")).toThrow(/Unknown capability/);
  });

  it("only mentions the four known roles", () => {
    const roles = new Set(Object.values(PERMISSIONS).flat());
    expect([...roles].sort()).toEqual(["admin", "auditor", "field", "warehouse"]);
  });
});

// Copy of the PERMISSIONS table in backend/app/core/permissions.py (and of the
// expected matrix in backend/app/tests/test_permissions.py). If you change the
// backend table, change this literal AND auth/permissions.js in the same PR:
// this test is what notices when the two drift apart.
const BACKEND_MATRIX = {
  manage_users: ["admin"],
  edit_donations: ["admin"],
  view_donations: ["admin", "warehouse", "auditor"],
  manage_procurement: ["warehouse"],
  view_purchases: ["admin", "warehouse", "auditor"],
  verify_receipt_hash: ["admin", "warehouse", "auditor"],
  record_stock_movements: ["warehouse"],
  view_inventory: ["admin", "warehouse", "field", "auditor"],
  register_beneficiary: ["admin", "field"],
  assign_beneficiary: ["admin"],
  view_beneficiary: ["admin", "field", "auditor"],
  sign_distribution: ["field"],
  verify_distribution_signature: ["admin", "field", "auditor"],
  view_audit_log: ["admin", "auditor"],
  view_certificates: ["admin", "field", "auditor"],
  revoke_certificates: ["admin"],
  manage_backups: ["admin"],
};

describe("PERMISSIONS mirrors the backend table", () => {
  it("has exactly the backend capabilities and roles", () => {
    expect(Object.keys(PERMISSIONS).sort()).toEqual(Object.keys(BACKEND_MATRIX).sort());
    for (const [capability, roles] of Object.entries(BACKEND_MATRIX)) {
      expect([...PERMISSIONS[capability]].sort(), capability).toEqual([...roles].sort());
    }
  });

  it("answers hasCapability for every role and capability like the backend", () => {
    for (const [capability, roles] of Object.entries(BACKEND_MATRIX)) {
      for (const role of ROLES) {
        expect(hasCapability(as(role), capability), `${role} / ${capability}`).toBe(roles.includes(role));
      }
    }
  });

  it("ROLES lists the four backend roles, and no others", () => {
    expect([...ROLES].sort()).toEqual(["admin", "auditor", "field", "warehouse"]);
    expect([...new Set(Object.values(PERMISSIONS).flat())].sort()).toEqual([...ROLES].sort());
  });
});
