// @vitest-environment jsdom
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setToken } from "../api/client.js";
import { USERS, apiError, callsTo, json, page, renderApp, resetBrowserState, signedInAs } from "../test-utils.jsx";

beforeEach(() => {
  setToken(null);
  resetBrowserState();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Synthetic rows shaped like the bodies in api_contracts.md.
const PERSON = { id: 7, full_name: "Synthetic Person Alpha", region: "Test Region North", status: "active" };
const RICE = { id: 11, sku: "RICE-5", name: "Rice", unit: "kg", quantity_on_hand: 40, status: "active" };
const OIL = { id: 12, sku: "OIL-1", name: "Cooking oil", unit: "l", quantity_on_hand: 3, status: "active" };
const DRAFT = {
  id: 5,
  beneficiary_id: 7,
  officer_id: 3,
  status: "draft",
  items: [{ item_id: 11, quantity: 10 }],
  created_at: "2026-12-09T08:00:00Z",
  completed_at: null,
  signed_at: null,
  cancelled_at: null,
  cancel_reason: null,
};

function routes(rows = [DRAFT], extra = {}) {
  return {
    "GET /api/distributions": () => json(200, page(rows)),
    "GET /api/beneficiaries": () => json(200, page([PERSON])),
    "GET /api/items": () => json(200, page([RICE, OIL])),
    ...extra,
  };
}

async function open(rows, extra) {
  signedInAs(USERS.field, routes(rows, extra));
  renderApp("/distributions");
  await screen.findByRole("cell", { name: "5" });
}

describe("distributions page", () => {
  it("lists the officer's distributions with beneficiary and item names", async () => {
    await open();
    const [url] = callsTo("GET /api/distributions")[0];
    expect(url).toBe("/api/distributions?page=1&page_size=20");
    const row = screen.getAllByRole("row")[1];
    await waitFor(() => expect(within(row).getByText("#7 Synthetic Person Alpha")).toBeTruthy());
    expect(within(row).getByText("10 x Rice (kg)")).toBeTruthy();
    expect(within(row).getByRole("cell", { name: "draft" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Distributions" }).getAttribute("href")).toBe("/distributions");
  });

  it("asks only for active beneficiaries and items for the form", async () => {
    await open();
    const ben = new URL(callsTo("GET /api/beneficiaries")[0][0], "https://x");
    const items = new URL(callsTo("GET /api/items")[0][0], "https://x");
    expect(ben.searchParams.get("status")).toBe("active");
    expect(items.searchParams.get("status")).toBe("active");
  });

  it("creates a draft with several lines", async () => {
    const created = { ...DRAFT, id: 6, items: [{ item_id: 11, quantity: 2 }, { item_id: 12, quantity: 1 }] };
    await open([DRAFT], { "POST /api/distributions": () => json(201, created) });
    const user = userEvent.setup();
    await screen.findByRole("option", { name: /Rice \(40 kg in stock\)/ });
    await user.selectOptions(screen.getByLabelText("Beneficiary"), "7");
    await user.selectOptions(screen.getByLabelText("Item 1"), "11");
    await user.clear(screen.getByLabelText("Quantity 1"));
    await user.type(screen.getByLabelText("Quantity 1"), "2");
    await user.click(screen.getByRole("button", { name: "Add item" }));
    await user.selectOptions(screen.getByLabelText("Item 2"), "12");
    await user.click(screen.getByRole("button", { name: "Save draft" }));
    expect(await screen.findByRole("status")).toHaveProperty("textContent", "Distribution #6 saved as a draft.");
    const [, options] = callsTo("POST /api/distributions")[0];
    expect(JSON.parse(options.body)).toEqual({
      beneficiary_id: 7,
      items: [
        { item_id: 11, quantity: 2 },
        { item_id: 12, quantity: 1 },
      ],
    });
  });

  it("shows the server's 409 when a draft asks for more than is in stock", async () => {
    await open([DRAFT], {
      "POST /api/distributions": () => apiError(409, "STOCK_TOO_LOW", "Not enough stock for this distribution"),
    });
    const user = userEvent.setup();
    await screen.findByRole("option", { name: /Cooking oil/ });
    await user.selectOptions(screen.getByLabelText("Beneficiary"), "7");
    await user.selectOptions(screen.getByLabelText("Item 1"), "12");
    await user.clear(screen.getByLabelText("Quantity 1"));
    await user.type(screen.getByLabelText("Quantity 1"), "9");
    await user.click(screen.getByRole("button", { name: "Save draft" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Not enough stock for this distribution");
    expect(alert.textContent).toContain("STOCK_TOO_LOW");
  });

  it("completes a draft only after a second click", async () => {
    await open([DRAFT], {
      "POST /api/distributions/5/complete": () => json(200, { ...DRAFT, status: "completed" }),
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Complete distribution 5" }));
    expect(callsTo("POST /api/distributions/5/complete")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Yes, complete #5" }));
    expect(await screen.findByRole("status")).toHaveProperty(
      "textContent",
      "Distribution #5 completed; stock updated."
    );
    expect(callsTo("POST /api/distributions/5/complete")).toHaveLength(1);
    await waitFor(() => expect(callsTo("GET /api/distributions")).toHaveLength(2));
  });

  it("shows STOCK_TOO_LOW from complete and keeps the draft", async () => {
    await open([DRAFT], {
      "POST /api/distributions/5/complete": () => apiError(409, "STOCK_TOO_LOW", "Not enough stock for this movement"),
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Complete distribution 5" }));
    await user.click(screen.getByRole("button", { name: "Yes, complete #5" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("STOCK_TOO_LOW");
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("cancels a draft with a reason", async () => {
    await open([DRAFT], {
      "POST /api/distributions/5/cancel": () => json(200, { ...DRAFT, status: "cancelled" }),
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Cancel distribution 5" }));
    await user.type(screen.getByLabelText("Reason (no personal details)"), "  Duplicate visit ");
    await user.click(screen.getByRole("button", { name: "Cancel draft #5" }));
    expect(await screen.findByRole("status")).toHaveProperty("textContent", "Distribution #5 cancelled.");
    const [, options] = callsTo("POST /api/distributions/5/cancel")[0];
    expect(JSON.parse(options.body)).toEqual({ reason: "Duplicate visit" });
  });

  it("offers no actions on completed or cancelled rows", async () => {
    await open([
      { ...DRAFT, status: "completed", completed_at: "2026-12-09T09:00:00Z" },
      { ...DRAFT, id: 9, status: "cancelled", cancel_reason: "Duplicate visit" },
    ]);
    expect(screen.queryByRole("button", { name: /Complete distribution/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Cancel distribution/ })).toBeNull();
    expect(screen.getByRole("cell", { name: "cancelled (Duplicate visit)" })).toBeTruthy();
  });

  it("sends the status filter and resets to page 1", async () => {
    await open();
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Filter by status"), "completed");
    await waitFor(() => expect(callsTo("GET /api/distributions")).toHaveLength(2));
    const url = new URL(callsTo("GET /api/distributions")[1][0], "https://x");
    expect(url.searchParams.get("status")).toBe("completed");
    expect(url.searchParams.get("page")).toBe("1");
  });
});

describe("distributions route guard", () => {
  it.each(["warehouse"])("%s opening /distributions gets the 403 page and no API call", async (role) => {
    signedInAs(USERS[role], routes());
    renderApp("/distributions");
    expect(await screen.findByRole("heading", { name: /403|not allowed|forbidden/i })).toBeTruthy();
    expect(callsTo("GET /api/distributions")).toHaveLength(0);
    expect(screen.queryByRole("link", { name: "Distributions" })).toBeNull();
  });
});

describe("signing and verifying", () => {
  const SIGNED = { ...DRAFT, status: "signed" };
  const ACK = { id: 3, version: 1, signed_at: "2026-12-12T18:00:00Z", certificate_serial: "abc123" };
  const good = { signature_valid: true, payload_hash_match: true, certificate_status: "valid", previous_version_linked: true };
  const acks = (result) => ({
    "GET /api/distributions/5/acknowledgments": () => json(200, [ACK]),
    "POST /api/acknowledgments/3/verify": () => json(200, result),
  });

  it("signs a completed distribution with only the password", async () => {
    const user = userEvent.setup();
    await open([{ ...DRAFT, status: "completed" }], { "POST /api/distributions/5/sign": () => json(200, {}) });
    await user.click(screen.getByRole("button", { name: "Sign distribution 5" }));
    await user.type(screen.getByLabelText("Your login password"), "synthetic-pass-123");
    await user.click(screen.getByRole("button", { name: "Sign #5" }));
    await screen.findByText("Distribution #5 signed.");
    const [, options] = callsTo("POST /api/distributions/5/sign")[0];
    expect(JSON.parse(options.body)).toEqual({ password: "synthetic-pass-123" });
  });

  it("shows a wrong password error and clears the field", async () => {
    const user = userEvent.setup();
    await open([{ ...DRAFT, status: "completed" }], {
      "POST /api/distributions/5/sign": () => apiError(403, "INVALID_CREDENTIALS", "Wrong password"),
    });
    await user.click(screen.getByRole("button", { name: "Sign distribution 5" }));
    await user.type(screen.getByLabelText("Your login password"), "wrong-pass-1234");
    await user.click(screen.getByRole("button", { name: "Sign #5" }));
    await screen.findByText(/Wrong password/);
    expect(screen.getByLabelText("Your login password").value).toBe("");
  });

  it.each(["admin", "auditor"])("%s can verify but sees no create or sign controls or names", async (role) => {
    const user = userEvent.setup();
    signedInAs(USERS[role], routes([SIGNED, { ...DRAFT, id: 6, status: "completed" }], acks(good)));
    renderApp("/distributions");
    await user.click(await screen.findByRole("button", { name: "Show signatures of distribution 5" }));
    await user.click(await screen.findByRole("button", { name: "Verify version 1" }));
    await screen.findByText("All checks passed");
    expect(screen.queryByRole("heading", { name: "New distribution" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign distribution 6" })).toBeNull();
    expect(callsTo("GET /api/beneficiaries")).toHaveLength(0);
  });

  it("explains a tampered record and a revoked certificate", async () => {
    const user = userEvent.setup();
    await open([SIGNED], acks({ ...good, signature_valid: false, payload_hash_match: false, certificate_status: "revoked" }));
    await user.click(screen.getByRole("button", { name: "Show signatures of distribution 5" }));
    await user.click(await screen.findByRole("button", { name: "Verify version 1" }));
    await screen.findByText("Verification failed");
    expect(screen.getByText("Record has changed since signing")).toBeTruthy();
    expect(screen.getByText("Officer certificate is revoked")).toBeTruthy();
  });
});
