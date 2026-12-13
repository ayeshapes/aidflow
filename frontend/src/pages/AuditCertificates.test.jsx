// @vitest-environment jsdom
import { cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setToken } from "../api/client.js";
import { USERS, callsTo, json, page, renderApp, resetBrowserState, signedInAs } from "../test-utils.jsx";

beforeEach(() => {
  setToken(null);
  resetBrowserState();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ENTRY = { id: 9, created_at: "2026-12-13T10:00:00Z", actor_id: 1, action: "backup_create", target: "backup:1", outcome: "success", details: null };
const CERT = {
  serial: "abc123", user_id: 3, subject_cn: "field1", fingerprint_sha256: "ff00", status: "active",
  not_before: "2026-12-12T00:00:00Z", not_after: "2027-12-12T00:00:00Z", revocation_reason: null,
};

describe("audit log page", () => {
  it("lists entries and reports a broken chain", async () => {
    const user = userEvent.setup();
    signedInAs(USERS.auditor, {
      "GET /api/audit-logs": () => json(200, page([ENTRY])),
      "POST /api/audit-logs/verify": () => json(200, { valid: false, checked: 9, first_bad_id: 4, head_hash: "aa" }),
    });
    renderApp("/audit");
    expect(await screen.findByRole("cell", { name: "backup_create" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Verify chain" }));
    await screen.findByText("Chain broken at entry #4.");
  });
});

describe("certificates page", () => {
  it("lets an admin revoke after confirming", async () => {
    const user = userEvent.setup();
    signedInAs(USERS.admin, {
      "GET /api/certificates": () => json(200, page([CERT])),
      "POST /api/certificates/abc123/revoke": () => json(200, { ...CERT, status: "revoked" }),
    });
    renderApp("/certificates");
    await user.click(await screen.findByRole("button", { name: "Revoke certificate of field1" }));
    expect(callsTo("POST /api/certificates/abc123/revoke")).toHaveLength(0);
    await user.selectOptions(screen.getByLabelText("Reason"), "superseded");
    await user.click(screen.getByRole("button", { name: "Yes, revoke" }));
    await screen.findByText("Certificate of field1 revoked.");
    const [, options] = callsTo("POST /api/certificates/abc123/revoke")[0];
    expect(JSON.parse(options.body)).toEqual({ reason: "superseded" });
  });

  it("shows a field officer no revoke button", async () => {
    signedInAs(USERS.field, { "GET /api/certificates": () => json(200, page([CERT])) });
    renderApp("/certificates");
    await screen.findByRole("cell", { name: "field1" });
    expect(screen.queryByRole("button", { name: /Revoke/ })).toBeNull();
  });
});
