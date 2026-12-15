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

const ROW = { id: 4, filename: "aidflow_20261213T100000Z.pgdump.enc", status: "completed", size_bytes: 2048, error: null, created_at: "2026-12-13T10:00:00Z" };

describe("backups page", () => {
  it("test-restores only after the file name is typed and shows the timing", async () => {
    const user = userEvent.setup();
    signedInAs(USERS.admin, {
      "GET /api/backups": () => json(200, page([ROW])),
      "POST /api/backups/4/restore": () =>
        json(200, { ok: true, error: null, rows_expected: 9, rows_restored: 9, audit_chain_valid: true, total_seconds: 2.5, steps_seconds: { verify: 0.1 } }),
    });
    renderApp("/backups");
    await user.click(await screen.findByRole("button", { name: "Test restore backup 4" }));
    expect(callsTo("POST /api/backups/4/restore")).toHaveLength(0);
    const confirm = screen.getByRole("button", { name: "Yes, test-restore #4" });
    expect(confirm.disabled).toBe(true);
    await user.type(screen.getByLabelText("Type the file name to confirm"), "wrong.pgdump.enc");
    expect(confirm.disabled).toBe(true);
    await user.clear(screen.getByLabelText("Type the file name to confirm"));
    await user.type(screen.getByLabelText("Type the file name to confirm"), ROW.filename);
    await user.click(confirm);
    await screen.findByText("Total time: 2.5 s");
    const [, options] = callsTo("POST /api/backups/4/restore")[0];
    expect(JSON.parse(options.body)).toEqual({ confirm: ROW.filename });
  });

  it("is refused to a warehouse user without an API call", async () => {
    signedInAs(USERS.warehouse, {});
    renderApp("/backups");
    expect(await screen.findByRole("heading", { name: /403|not allowed|forbidden/i })).toBeTruthy();
    expect(callsTo("GET /api/backups")).toHaveLength(0);
  });
});
