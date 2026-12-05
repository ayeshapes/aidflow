// @vitest-environment jsdom
import { cleanup, screen } from "@testing-library/react";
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

// Synthetic rows shaped like the Supplier body in api_contracts.md.
const SUP_A = {
  id: 1,
  name: "Test Grain Traders",
  contact_name: "Contact One",
  contact_phone: "0300-1111111",
  address: "Plot 1, Test Area",
  status: "active",
  created_by: 2,
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
};
const SUP_B = { ...SUP_A, id: 2, name: "Sample Blankets Co", contact_name: null, contact_phone: null, address: null };

const listRoute = (items = [SUP_A, SUP_B]) => () => json(200, page(items));

async function openSuppliers(account = USERS.warehouse, routes = {}) {
  signedInAs(account, { "GET /api/suppliers": listRoute(), ...routes });
  renderApp("/suppliers");
  await screen.findByRole("cell", { name: "Test Grain Traders" });
}

describe("suppliers list", () => {
  it("loads from GET /api/suppliers with paging and shows each supplier", async () => {
    await openSuppliers();
    const [url, options] = callsTo("GET /api/suppliers")[0];
    expect(url).toBe("/api/suppliers?page=1&page_size=20");
    expect(options.headers.Authorization).toBe("Bearer tok");
    expect(screen.getByRole("cell", { name: "Sample Blankets Co" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "0300-1111111" })).toBeTruthy();
    expect(screen.getByText(/Page 1 of 1 \(2 suppliers\)/)).toBeTruthy();
  });

  it("paginates with the server", async () => {
    const seen = [];
    signedInAs(USERS.warehouse, {
      "GET /api/suppliers": (_o, url) => {
        const n = Number(new URL(url, "https://x").searchParams.get("page"));
        seen.push(n);
        return json(200, { items: [n === 1 ? SUP_A : SUP_B], total: 41, page: n, page_size: 20 });
      },
    });
    renderApp("/suppliers");
    const user = userEvent.setup();
    expect(await screen.findByText(/Page 1 of 3 \(41 suppliers\)/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Previous" }).disabled).toBe(true);
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("cell", { name: "Sample Blankets Co" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await screen.findByText(/Page 1 of 3/);
    expect(seen).toEqual([1, 2, 1]);
  });

  it("shows the 403 page when the server refuses the list", async () => {
    signedInAs(USERS.warehouse, { "GET /api/suppliers": () => apiError(403, "FORBIDDEN", "You do not have permission to do this") });
    renderApp("/suppliers");
    expect(await screen.findByText(/403 - Forbidden/)).toBeTruthy();
  });

  it("shows the server's message when the list fails", async () => {
    signedInAs(USERS.warehouse, {
      "GET /api/suppliers": () => apiError(422, "VALIDATION_ERROR", "Validation failed: page_size: too big"),
    });
    renderApp("/suppliers");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Validation failed: page_size: too big");
  });
});

describe("create supplier (manage_procurement)", () => {
  it("POSTs the supplier, leaves out empty optional fields, confirms and refreshes", async () => {
    let created = false;
    const NEW = { ...SUP_B, id: 3, name: "New Supplier", contact_name: "Someone" };
    await openSuppliers(USERS.warehouse, {
      "POST /api/suppliers": () => ((created = true), json(201, NEW)),
      "GET /api/suppliers": () => json(200, page(created ? [SUP_A, SUP_B, NEW] : [SUP_A, SUP_B])),
    });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Supplier name"), "New Supplier");
    await user.type(screen.getByLabelText("Contact name (optional)"), "Someone");
    await user.click(screen.getByRole("button", { name: "Create supplier" }));

    expect((await screen.findByRole("status")).textContent).toContain("Supplier New Supplier created.");
    expect(JSON.parse(callsTo("POST /api/suppliers")[0][1].body)).toEqual({ name: "New Supplier", contact_name: "Someone" });
    expect(await screen.findByRole("cell", { name: "New Supplier" })).toBeTruthy();
    expect(screen.getByLabelText("Supplier name").value).toBe("");
  });

  it("409: shows the server's duplicate message as received and keeps the input", async () => {
    await openSuppliers(USERS.warehouse, {
      "POST /api/suppliers": () => apiError(409, "DUPLICATE", "A supplier with this name already exists"),
    });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Supplier name"), "Test Grain Traders");
    await user.click(screen.getByRole("button", { name: "Create supplier" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Conflict");
    expect(alert.textContent).toContain("A supplier with this name already exists");
    expect(alert.textContent).toContain("DUPLICATE");
    expect(screen.getByLabelText("Supplier name").value).toBe("Test Grain Traders");
  });

  it("403 on create shows the message in place", async () => {
    await openSuppliers(USERS.warehouse, {
      "POST /api/suppliers": () => apiError(403, "FORBIDDEN", "You do not have permission to do this"),
    });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Supplier name"), "X");
    await user.click(screen.getByRole("button", { name: "Create supplier" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Your role does not allow this action.");
    expect(screen.getByRole("cell", { name: "Test Grain Traders" })).toBeTruthy();
  });
});

describe("suppliers: role views", () => {
  it("warehouse sees the create form and the menu link", async () => {
    await openSuppliers(USERS.warehouse);
    expect(screen.getByRole("button", { name: "Create supplier" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Suppliers" }).getAttribute("href")).toBe("/suppliers");
  });

  it.each(["admin", "auditor"])("%s sees a read-only list: no form, no inputs", async (role) => {
    await openSuppliers(USERS[role]);
    expect(screen.queryByRole("button", { name: "Create supplier" })).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByRole("link", { name: "Suppliers" }).getAttribute("href")).toBe("/suppliers");
  });

  it("field gets the 403 page, no API call and no menu link", async () => {
    signedInAs(USERS.field, { "GET /api/suppliers": listRoute() });
    renderApp("/suppliers");
    expect(await screen.findByText(/403 - Forbidden/)).toBeTruthy();
    expect(callsTo("GET /api/suppliers")).toHaveLength(0);
    expect(screen.queryByRole("link", { name: "Suppliers" })).toBeNull();
  });
});
