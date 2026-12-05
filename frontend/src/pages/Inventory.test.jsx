// @vitest-environment jsdom
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setToken } from "../api/client.js";
import { USERS, apiError, callsTo, json, page, renderApp, resetBrowserState, signedInAs } from "../test-utils.jsx";
import { CODE_MESSAGES } from "./Purchases.jsx";

beforeEach(() => {
  setToken(null);
  resetBrowserState();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Synthetic rows shaped like the Item / Movement bodies in api_contracts.md.
const RICE = {
  id: 7,
  sku: "RICE-5KG",
  name: "Rice bag 5 kg",
  unit: "bag",
  quantity_on_hand: 40,
  reorder_level: 10,
  status: "active",
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
};
const BLANKET = { ...RICE, id: 8, sku: "BLANKET", name: "Wool blanket", unit: "piece", quantity_on_hand: 3, reorder_level: 5 };
const IN_MOVE = {
  id: 21,
  item_id: 7,
  movement_type: "IN",
  quantity: 40,
  reason: "purchase_receipt",
  reference_id: 2,
  note: null,
  user_id: 2,
  created_at: "2026-11-22T09:30:00Z",
};
const ADJ_MOVE = { ...IN_MOVE, id: 22, item_id: 8, movement_type: "OUT", quantity: 2, reason: "adjustment_count", reference_id: null, note: "count after audit" };

const baseRoutes = () => ({
  "GET /api/items": () => json(200, page([RICE, BLANKET])),
  "GET /api/inventory/movements": () => json(200, page([ADJ_MOVE, IN_MOVE])),
});

async function openInventory(account = USERS.warehouse, routes = {}) {
  signedInAs(account, { ...baseRoutes(), ...routes });
  renderApp("/inventory");
  await screen.findByRole("cell", { name: "Rice bag 5 kg" });
  await screen.findByRole("cell", { name: "M21" });
}
const itemRow = (name) => screen.getByRole("cell", { name }).closest("tr");
const moveRow = (id) => screen.getByRole("cell", { name: `M${id}` }).closest("tr");

async function fillAdjustment(user, { item = "8", direction = "out", quantity = "2", note = "count after audit" } = {}) {
  await user.type(screen.getByLabelText("Item ID"), item);
  await user.selectOptions(screen.getByLabelText("Direction"), direction);
  await user.type(screen.getByLabelText("Quantity"), quantity);
  if (note) await user.type(screen.getByLabelText("Reason (required)"), note);
  await user.click(screen.getByRole("button", { name: "Record adjustment" }));
}

describe("inventory page: stock and movements", () => {
  it.each(["admin", "warehouse", "field", "auditor"])("shows stock and movement history to %s", async (role) => {
    await openInventory(USERS[role]);
    expect(callsTo("GET /api/items")[0][0]).toBe("/api/items?page=1&page_size=20");
    expect(callsTo("GET /api/inventory/movements")[0][0]).toBe("/api/inventory/movements?page=1&page_size=20");
    expect(within(itemRow("Rice bag 5 kg")).getByText("40")).toBeTruthy();
    expect(screen.getByText(/Page 1 of 1 \(2 items\)/)).toBeTruthy();
    expect(screen.getByText(/Page 1 of 1 \(2 movements\)/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Inventory" }).getAttribute("href")).toBe("/inventory");
  });

  it("marks items at or below their reorder level as low", async () => {
    await openInventory(USERS.field);
    expect(within(itemRow("Wool blanket")).getByText("(low)")).toBeTruthy();
    expect(within(itemRow("Rice bag 5 kg")).queryByText("(low)")).toBeNull();
  });

  it("shows movements in the server's order with readable reasons and notes", async () => {
    await openInventory(USERS.auditor);
    const ids = screen.getAllByRole("cell", { name: /^M\d+$/ }).map((c) => c.textContent);
    expect(ids).toEqual(["M22", "M21"]); // newest first, as the server sends them
    expect(within(moveRow(21)).getByText("Purchase received")).toBeTruthy();
    expect(within(moveRow(21)).getByText("2026-11-22 09:30 UTC")).toBeTruthy();
    expect(within(moveRow(22)).getByText("Adjustment (count)")).toBeTruthy();
    expect(within(moveRow(22)).getByText("count after audit")).toBeTruthy();
    expect(within(moveRow(22)).getByText("OUT")).toBeTruthy();
  });

  it("a 403 from the server shows the Forbidden page", async () => {
    signedInAs(USERS.field, {
      ...baseRoutes(),
      "GET /api/inventory/movements": () => apiError(403, "FORBIDDEN", "Not allowed"),
    });
    renderApp("/inventory");
    expect(await screen.findByText("403 - Forbidden")).toBeTruthy();
  });

  it("shows a server error on a list", async () => {
    signedInAs(USERS.admin, {
      ...baseRoutes(),
      "GET /api/items": () => apiError(500, "INTERNAL_ERROR", "Database unavailable"),
    });
    renderApp("/inventory");
    expect(await screen.findByText("Database unavailable")).toBeTruthy();
  });
});

describe("inventory page: read-only roles", () => {
  it.each(["admin", "field", "auditor"])("%s sees no adjustment form", async (role) => {
    await openInventory(USERS[role]);
    expect(screen.queryByRole("heading", { name: "Stock adjustment" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Record adjustment" })).toBeNull();
    expect(screen.queryByLabelText("Reason (required)")).toBeNull();
  });
});

describe("inventory page: adjustment (warehouse)", () => {
  it("records an adjustment and reloads stock and movements", async () => {
    const user = userEvent.setup();
    const created = { ...ADJ_MOVE, id: 23 };
    await openInventory(USERS.warehouse, { "POST /api/inventory/adjustments": () => json(201, created) });
    await fillAdjustment(user);

    expect(await screen.findByText("Adjustment #23 recorded: OUT 2 for item 8.")).toBeTruthy();
    expect(JSON.parse(callsTo("POST /api/inventory/adjustments")[0][1].body)).toEqual({
      item_id: 8,
      direction: "out",
      quantity: 2,
      note: "count after audit",
    });
    await waitFor(() => {
      expect(callsTo("GET /api/items")).toHaveLength(2);
      expect(callsTo("GET /api/inventory/movements")).toHaveLength(2);
    });
  });

  it("sends direction in for an increase", async () => {
    const user = userEvent.setup();
    await openInventory(USERS.warehouse, {
      "POST /api/inventory/adjustments": () => json(201, { ...ADJ_MOVE, id: 24, movement_type: "IN", quantity: 5 }),
    });
    await fillAdjustment(user, { direction: "in", quantity: "5", note: "found in storeroom" });
    expect(await screen.findByText("Adjustment #24 recorded: IN 5 for item 8.")).toBeTruthy();
    expect(JSON.parse(callsTo("POST /api/inventory/adjustments")[0][1].body).direction).toBe("in");
  });

  it("requires a written reason and sends nothing without one", async () => {
    const user = userEvent.setup();
    await openInventory();
    await fillAdjustment(user, { note: "" });
    expect(await screen.findByText("Write the reason for this adjustment.")).toBeTruthy();
    await user.type(screen.getByLabelText("Reason (required)"), "   ");
    await user.click(screen.getByRole("button", { name: "Record adjustment" }));
    expect(callsTo("POST /api/inventory/adjustments")).toHaveLength(0);
  });

  it("explains STOCK_TOO_LOW and keeps the form filled in", async () => {
    const user = userEvent.setup();
    await openInventory(USERS.warehouse, {
      "POST /api/inventory/adjustments": () => apiError(409, "STOCK_TOO_LOW", "Insufficient stock for item 8"),
    });
    await fillAdjustment(user, { quantity: "99" });
    expect(await screen.findByText("Insufficient stock for item 8")).toBeTruthy();
    expect(screen.getByText(CODE_MESSAGES.STOCK_TOO_LOW)).toBeTruthy();
    expect(screen.getByText(/code: STOCK_TOO_LOW \(HTTP 409\)/)).toBeTruthy();
    expect(screen.getByLabelText("Quantity").value).toBe("99");
  });

  it.each([
    [404, "ITEM_NOT_FOUND", "Item 999 not found"],
    [409, "INVALID_STATE", "Item is inactive"],
    [422, "VALIDATION_ERROR", "quantity must be greater than 0"],
  ])("shows the server's %s %s message", async (status, code, message) => {
    const user = userEvent.setup();
    await openInventory(USERS.warehouse, { "POST /api/inventory/adjustments": () => apiError(status, code, message) });
    await fillAdjustment(user);
    expect(await screen.findByText(message)).toBeTruthy();
  });

  it("shows a server 403 on the adjustment as an error", async () => {
    const user = userEvent.setup();
    await openInventory(USERS.warehouse, {
      "POST /api/inventory/adjustments": () => apiError(403, "FORBIDDEN", "Missing capability record_stock_movements"),
    });
    await fillAdjustment(user);
    expect(await screen.findByText("Missing capability record_stock_movements")).toBeTruthy();
  });
});
