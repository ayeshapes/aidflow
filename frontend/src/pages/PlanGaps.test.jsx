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

describe("plan items P3-02, P5-01, P1-02", () => {
  it("sends a correction with the complete list, dropping quantity 0", async () => {
    const user = userEvent.setup();
    const signed = {
      id: 5, beneficiary_id: 1, officer_id: 3, status: "signed", created_at: "2026-12-13T10:00:00Z",
      items: [{ item_id: 1, quantity: 3 }, { item_id: 2, quantity: 2 }],
    };
    signedInAs(USERS.field, {
      "GET /api/distributions": () => json(200, page([signed])),
      "GET /api/items": () => json(200, page([{ id: 1, name: "Rice", unit: "kg" }, { id: 2, name: "Oil", unit: "l" }])),
      "GET /api/beneficiaries": () => json(200, page([])),
      "POST /api/distributions/5/corrections": () => json(201, { version: 2 }),
    });
    renderApp("/distributions");
    await user.click(await screen.findByRole("button", { name: "Correct distribution 5" }));
    const rice = screen.getByLabelText("Rice (0 removes it)");
    await user.clear(rice);
    await user.type(rice, "1");
    const oil = screen.getByLabelText("Oil (0 removes it)");
    await user.clear(oil);
    await user.type(oil, "0");
    await user.type(screen.getByLabelText("Reason for the correction"), "Counted wrong");
    await user.type(screen.getByLabelText("Your login password"), "synthetic-pass-123");
    await user.click(screen.getByRole("button", { name: "Save correction" }));
    await screen.findByText("Distribution #5 corrected (version 2).");
    const [, options] = callsTo("POST /api/distributions/5/corrections")[0];
    expect(JSON.parse(options.body).items).toEqual([{ item_id: 1, quantity: 1 }]);
  });

  it("filters the audit log by user and date", async () => {
    const user = userEvent.setup();
    signedInAs(USERS.admin, { "GET /api/audit-logs": () => json(200, page([])) });
    renderApp("/audit");
    await user.type(await screen.findByLabelText("User number"), "3");
    await user.type(screen.getByLabelText("From date"), "2026-12-13");
    await vi.waitFor(() => {
      const url = String(callsTo("GET /api/audit-logs").at(-1)[0]);
      expect(url).toContain("actor_id=3");
      expect(url).toContain("from=2026-12-1");
    });
  });

  it("lists a purchase's receipts with the last check", async () => {
    const user = userEvent.setup();
    const purchase = {
      id: 1, reference_no: "PO-1", supplier_id: 1, items: [], total_amount: "10.00", ordered_on: null, status: "ordered",
    };
    signedInAs(USERS.auditor, {
      "GET /api/purchases": () => json(200, page([purchase])),
      "GET /api/purchases/1/receipts": () =>
        json(200, [{ id: 9, original_filename: "bill.pdf", last_verify: { valid: false, verified_at: "2026-12-13T10:00:00Z" } }]),
    });
    renderApp("/purchases");
    await user.click(await screen.findByRole("button", { name: "Show receipts of purchase #1" }));
    await screen.findByText(/TAMPERED when checked/);
  });
});
