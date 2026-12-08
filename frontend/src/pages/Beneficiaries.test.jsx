// @vitest-environment jsdom
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setToken } from "../api/client.js";
import { BENEFICIARY_PII, PERMISSIONS, beneficiaryPiiLevel } from "../auth/permissions.js";
import { USERS, apiError, callsTo, json, page, renderApp, resetBrowserState, signedInAs } from "../test-utils.jsx";

beforeEach(() => {
  setToken(null);
  resetBrowserState();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Synthetic rows shaped like the Beneficiary body in api_contracts.md, as the
// server returns them to each role (it does the redaction, not the page).
const BASE = {
  id: 7,
  household_size: 4,
  region: "Test Region North",
  status: "active",
  assigned_officer_id: 3,
  registered_by: 3,
  created_at: "2026-12-01T00:00:00Z",
};
const FULL = { ...BASE, full_name: "Synthetic Person Alpha", national_id: "00000-0000000-1", phone: "+92 300 0000001", address: "House 1, Test Street" };
const MASKED = { ...BASE, full_name: "******************lpha", national_id: "***********00-1", phone: "***********0001", address: "****************reet" };
const NONE = { ...BASE, full_name: null, national_id: null, phone: null, address: null };

const listRoute = (items) => () => json(200, page(items));

async function open(account, items, routes = {}) {
  signedInAs(account, { "GET /api/beneficiaries": listRoute(items), ...routes });
  renderApp("/beneficiaries");
  await screen.findByRole("cell", { name: "Test Region North" });
}

describe("beneficiaries list", () => {
  it("loads from GET /api/beneficiaries with paging and shows a field officer full details", async () => {
    await open(USERS.field, [FULL]);
    const [url, options] = callsTo("GET /api/beneficiaries")[0];
    expect(url).toBe("/api/beneficiaries?page=1&page_size=20");
    expect(options.headers.Authorization).toBe("Bearer tok");
    expect(screen.getByRole("cell", { name: "Synthetic Person Alpha" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "+92 300 0000001" })).toBeTruthy();
    expect(screen.getByText(/full personal details/)).toBeTruthy();
    expect(screen.getByText(/Page 1 of 1 \(1 beneficiaries\)/)).toBeTruthy();
  });

  it("shows an admin the masked values the server sends", async () => {
    await open(USERS.admin, [MASKED]);
    expect(screen.getByRole("cell", { name: "******************lpha" })).toBeTruthy();
    expect(screen.getByText(/masked for your role/)).toBeTruthy();
  });

  it("shows an auditor 'hidden' instead of personal details, and no forms", async () => {
    await open(USERS.auditor, [NONE]);
    const row = screen.getAllByRole("row")[1];
    expect(within(row).getAllByRole("cell", { name: "hidden" })).toHaveLength(4);
    expect(screen.getByText(/hidden for your role/)).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Register beneficiary" })).toBeNull();
    expect(screen.queryByRole("form", { name: "Assign to officer" })).toBeNull();
  });

  it("sends region and status filters to the server and resets to page 1", async () => {
    await open(USERS.admin, [MASKED]);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Filter by region"), "Test Region North");
    await user.selectOptions(screen.getByLabelText("Filter by status"), "inactive");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(callsTo("GET /api/beneficiaries")).toHaveLength(2));
    const url = new URL(callsTo("GET /api/beneficiaries")[1][0], "https://x");
    expect(url.searchParams.get("region")).toBe("Test Region North");
    expect(url.searchParams.get("status")).toBe("inactive");
    expect(url.searchParams.get("page")).toBe("1");
  });

  it("paginates with the server", async () => {
    signedInAs(USERS.admin, {
      "GET /api/beneficiaries": (_o, url) => {
        const n = Number(new URL(url, "https://x").searchParams.get("page"));
        return json(200, { items: [{ ...MASKED, id: n }], total: 41, page: n, page_size: 20 });
      },
    });
    renderApp("/beneficiaries");
    const user = userEvent.setup();
    await screen.findByText(/Page 1 of 3/);
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText(/Page 2 of 3/)).toBeTruthy();
  });

  it("shows the server's 403 as the forbidden page", async () => {
    signedInAs(USERS.field, { "GET /api/beneficiaries": () => apiError(403, "FORBIDDEN", "You do not have permission to do this") });
    renderApp("/beneficiaries");
    expect(await screen.findByRole("heading", { name: /forbidden|not allowed|permission/i })).toBeTruthy();
  });

  it("is not offered to the warehouse role (route guard and menu)", async () => {
    signedInAs(USERS.warehouse);
    renderApp("/beneficiaries");
    expect(await screen.findByRole("heading", { name: /forbidden|not allowed|permission/i })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Beneficiaries" })).toBeNull();
    expect(callsTo("GET /api/beneficiaries")).toHaveLength(0);
  });
});

describe("registering", () => {
  it("a field officer registers with no officer field; only filled fields are sent", async () => {
    let posted;
    await open(USERS.field, [FULL], {
      "POST /api/beneficiaries": (o) => {
        posted = JSON.parse(o.body);
        return json(201, { ...FULL, id: 8 });
      },
    });
    const user = userEvent.setup();
    expect(screen.queryByLabelText(/Assigned field officer/)).toBeNull();
    await user.type(screen.getByLabelText("Full name"), "Synthetic Person Beta");
    await user.clear(screen.getByLabelText("Household size"));
    await user.type(screen.getByLabelText("Household size"), "3");
    await user.type(screen.getByLabelText("Region"), "R2");
    await user.click(screen.getByRole("button", { name: "Register beneficiary" }));
    expect(await screen.findByRole("status")).toHaveProperty("textContent", "Beneficiary #8 registered.");
    expect(posted).toEqual({ full_name: "Synthetic Person Beta", household_size: 3, region: "R2" });
    expect(callsTo("GET /api/beneficiaries").length).toBeGreaterThanOrEqual(2);
  });

  it("an admin may pick an officer, and the server's 422 is shown", async () => {
    let posted;
    await open(USERS.admin, [MASKED], {
      "POST /api/beneficiaries": (o) => {
        posted = JSON.parse(o.body);
        return apiError(422, "VALIDATION_ERROR", "assigned officer must be an active field officer");
      },
    });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Full name"), "Synthetic Person Gamma");
    await user.type(screen.getByLabelText("Region"), "R3");
    await user.type(screen.getByLabelText(/Assigned field officer/), "2");
    await user.click(screen.getByRole("button", { name: "Register beneficiary" }));
    expect((await screen.findByRole("alert")).textContent).toContain("assigned officer must be an active field officer");
    expect(posted.assigned_officer_id).toBe(2);
  });
});

describe("assigning", () => {
  it("is offered to admin only and posts {officer_id}", async () => {
    await open(USERS.admin, [MASKED], {
      "POST /api/beneficiaries/7/assign": () => json(200, { ...MASKED, assigned_officer_id: 5 }),
    });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Beneficiary ID"), "7");
    await user.type(screen.getByLabelText("Field officer ID"), "5");
    await user.click(screen.getByRole("button", { name: "Assign" }));
    expect((await screen.findByRole("status")).textContent).toBe("Beneficiary #7 assigned to officer #5.");
    expect(JSON.parse(callsTo("POST /api/beneficiaries/7/assign")[0][1].body)).toEqual({ officer_id: 5 });
  });

  it("is not offered to a field officer", async () => {
    await open(USERS.field, [FULL]);
    expect(screen.queryByLabelText("Field officer ID")).toBeNull();
  });
});

describe("PII mirror", () => {
  it("matches BENEFICIARY_PII in permissions.py and covers every role that can view", () => {
    expect(BENEFICIARY_PII).toEqual({ admin: "masked", field: "full", auditor: "none" });
    for (const role of PERMISSIONS.view_beneficiary) expect(Object.hasOwn(BENEFICIARY_PII, role)).toBe(true);
    expect(beneficiaryPiiLevel({ role: "warehouse" })).toBe("none");
    expect(beneficiaryPiiLevel(null)).toBe("none");
  });
});
