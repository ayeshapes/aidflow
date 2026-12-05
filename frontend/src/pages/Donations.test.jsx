// @vitest-environment jsdom
import { cleanup, screen, within } from "@testing-library/react";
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

// Synthetic rows shaped like the Donor / Donation bodies in api_contracts.md.
const DONOR_A = {
  id: 1,
  donor_type: "organization",
  display_name: "Test Relief Org",
  email: "contact@example.test",
  phone: null,
  status: "active",
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
};
const DONOR_B = { ...DONOR_A, id: 2, donor_type: "individual", display_name: "Donor Two", email: null, phone: "0300-0000000" };
const CASH = {
  id: 10,
  donor_id: 1,
  donation_type: "cash",
  amount: "1250.5",
  currency: "PKR",
  description: null,
  received_on: "2026-11-15",
  status: "recorded",
  void_reason: null,
  created_by: 1,
  created_at: "2026-11-15T00:00:00Z",
  updated_at: "2026-11-15T00:00:00Z",
};
const IN_KIND = { ...CASH, id: 11, donation_type: "in_kind", amount: null, description: "20 blankets" };
const VOID = { ...CASH, id: 12, amount: "300.00", status: "void", void_reason: "duplicate entry" };

const baseRoutes = () => ({
  "GET /api/donors": () => json(200, page([DONOR_A, DONOR_B])),
  "GET /api/donations": () => json(200, page([CASH, IN_KIND, VOID])),
});

async function openDonations(account = USERS.admin, routes = {}) {
  signedInAs(account, { ...baseRoutes(), ...routes });
  renderApp("/donations");
  await screen.findByRole("cell", { name: "Test Relief Org" });
  await screen.findByRole("cell", { name: "20 blankets" });
}
const donationRow = (id) => screen.getByRole("cell", { name: `#${id}` }).closest("tr");

describe("donations page: lists", () => {
  it("loads donors and donations from the API with paging parameters", async () => {
    await openDonations();
    expect(callsTo("GET /api/donors")[0][0]).toBe("/api/donors?page=1&page_size=20");
    expect(callsTo("GET /api/donations")[0][0]).toBe("/api/donations?page=1&page_size=20");
    expect(callsTo("GET /api/donations")[0][1].headers.Authorization).toBe("Bearer tok");
    expect(screen.getByText(/Page 1 of 1 \(2 donors\)/)).toBeTruthy();
    expect(screen.getByText(/Page 1 of 1 \(3 donations\)/)).toBeTruthy();
  });

  it("shows amounts with two decimals and the currency; in-kind has no amount", async () => {
    await openDonations();
    expect(within(donationRow(10)).getByText("1250.50 PKR")).toBeTruthy();
    expect(within(donationRow(12)).getByText("300.00 PKR")).toBeTruthy();
    expect(within(donationRow(11)).queryByText(/PKR/)).toBeNull();
  });

  it("shows donor contact data exactly as the server returns it", async () => {
    await openDonations();
    expect(screen.getByRole("cell", { name: "contact@example.test" })).toBeTruthy();
    expect(screen.getByRole("cell", { name: "0300-0000000" })).toBeTruthy();
  });

  it("shows the void reason on cancelled donations", async () => {
    await openDonations();
    expect(within(donationRow(12)).getByText(/duplicate entry/)).toBeTruthy();
  });

  it("paginates donations with the server", async () => {
    const seen = [];
    signedInAs(USERS.admin, {
      ...baseRoutes(),
      "GET /api/donations": (_o, url) => {
        const n = Number(new URL(url, "https://x").searchParams.get("page"));
        seen.push(n);
        return json(200, { items: [n === 1 ? CASH : IN_KIND], total: 25, page: n, page_size: 20 });
      },
    });
    renderApp("/donations");
    const user = userEvent.setup();
    const section = within(await screen.findByRole("region", { name: "Donations" }));
    expect(await section.findByText(/Page 1 of 2 \(25 donations\)/)).toBeTruthy();
    await user.click(section.getByRole("button", { name: "Next" }));
    expect(await section.findByText(/Page 2 of 2/)).toBeTruthy();
    expect(section.getByRole("cell", { name: "20 blankets" })).toBeTruthy();
    expect(section.getByRole("button", { name: "Next" }).disabled).toBe(true);
    await user.click(section.getByRole("button", { name: "Previous" }));
    await section.findByText(/Page 1 of 2/);
    expect(seen).toEqual([1, 2, 1]);
  });

  it("paginates donors with the server", async () => {
    const seen = [];
    signedInAs(USERS.admin, {
      ...baseRoutes(),
      "GET /api/donors": (_o, url) => {
        const n = Number(new URL(url, "https://x").searchParams.get("page"));
        seen.push(n);
        return json(200, { items: [n === 1 ? DONOR_A : DONOR_B], total: 21, page: n, page_size: 20 });
      },
    });
    renderApp("/donations");
    const section = within(await screen.findByRole("region", { name: "Donors" }));
    await section.findByText(/Page 1 of 2 \(21 donors\)/);
    await userEvent.setup().click(section.getByRole("button", { name: "Next" }));
    expect(await section.findByRole("cell", { name: "Donor Two" })).toBeTruthy();
    expect(seen).toEqual([1, 2]);
  });

  it("shows the 403 page when the server refuses a list", async () => {
    signedInAs(USERS.admin, {
      ...baseRoutes(),
      "GET /api/donations": () => apiError(403, "FORBIDDEN", "You do not have permission to do this"),
    });
    renderApp("/donations");
    expect(await screen.findByText(/403 - Forbidden/)).toBeTruthy();
  });

  it("shows the server's message when a list fails", async () => {
    signedInAs(USERS.admin, {
      ...baseRoutes(),
      "GET /api/donors": () => apiError(503, "DB_UNAVAILABLE", "Database is not reachable"),
    });
    renderApp("/donations");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Database is not reachable");
    expect(alert.textContent).toContain("DB_UNAVAILABLE");
  });
});

describe("donations page: create donor (edit_donations)", () => {
  it("POSTs the donor, leaves out empty optional fields, confirms and refreshes", async () => {
    let created = false;
    const NEW = { ...DONOR_B, id: 3, display_name: "New Donor", phone: null };
    await openDonations(USERS.admin, {
      "POST /api/donors": () => ((created = true), json(201, NEW)),
      "GET /api/donors": () => json(200, page(created ? [DONOR_A, DONOR_B, NEW] : [DONOR_A, DONOR_B])),
    });
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Donor type"), "individual");
    await user.type(screen.getByLabelText("Display name"), "New Donor");
    await user.type(screen.getByLabelText("Email (optional)"), "new@example.test");
    await user.click(screen.getByRole("button", { name: "Create donor" }));

    expect((await screen.findByRole("status")).textContent).toContain("Donor New Donor created.");
    expect(JSON.parse(callsTo("POST /api/donors")[0][1].body)).toEqual({
      donor_type: "individual",
      display_name: "New Donor",
      email: "new@example.test",
    });
    expect(await screen.findByRole("cell", { name: "New Donor" })).toBeTruthy();
    expect(screen.getByLabelText("Display name").value).toBe("");
  });

  it("shows the server's validation message as received and keeps the input", async () => {
    await openDonations(USERS.admin, {
      "POST /api/donors": () => apiError(422, "VALIDATION_ERROR", "Validation failed: body.email: value is not a valid email address"),
    });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Display name"), "Someone");
    await user.type(screen.getByLabelText("Email (optional)"), "not-an-email");
    await user.click(screen.getByRole("button", { name: "Create donor" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Validation failed: body.email: value is not a valid email address");
    expect(screen.getByLabelText("Display name").value).toBe("Someone");
  });
});

describe("donations page: create donation (edit_donations)", () => {
  it("POSTs a cash donation with the amount as a string and refreshes the list", async () => {
    let created = false;
    const NEW = { ...CASH, id: 13, amount: "99.90", received_on: "2026-12-01" };
    await openDonations(USERS.admin, {
      "POST /api/donations": () => ((created = true), json(201, NEW)),
      "GET /api/donations": () => json(200, page(created ? [CASH, IN_KIND, VOID, NEW] : [CASH, IN_KIND, VOID])),
    });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Donor ID"), "1");
    await user.type(screen.getByLabelText("Amount (PKR)"), "99.9");
    const date = screen.getByLabelText("Received on");
    await user.clear(date);
    await user.type(date, "2026-12-01");
    await user.click(screen.getByRole("button", { name: "Record donation" }));

    expect((await screen.findByRole("status")).textContent).toContain("Donation #13 recorded (99.90 PKR).");
    expect(JSON.parse(callsTo("POST /api/donations")[0][1].body)).toEqual({
      donor_id: 1,
      donation_type: "cash",
      amount: "99.9",
      received_on: "2026-12-01",
    });
    expect(within(await screen.findByRole("cell", { name: "#13" }).then((c) => c.closest("tr"))).getByText("99.90 PKR")).toBeTruthy();
  });

  it("sends an in-kind donation with a description and no amount", async () => {
    await openDonations(USERS.admin, { "POST /api/donations": () => json(201, { ...IN_KIND, id: 14 }) });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Donor ID"), "2");
    await user.selectOptions(screen.getByLabelText("Donation type"), "in_kind");
    expect(screen.queryByLabelText("Amount (PKR)")).toBeNull();
    await user.type(screen.getByLabelText("Description"), "20 blankets");
    await user.click(screen.getByRole("button", { name: "Record donation" }));
    await screen.findByRole("status");
    const body = JSON.parse(callsTo("POST /api/donations")[0][1].body);
    expect(body).toMatchObject({ donor_id: 2, donation_type: "in_kind", description: "20 blankets" });
    expect(body).not.toHaveProperty("amount");
  });

  it("shows the server's error message as received", async () => {
    await openDonations(USERS.admin, {
      "POST /api/donations": () => apiError(404, "DONOR_NOT_FOUND", "Donor not found"),
    });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Donor ID"), "999");
    await user.type(screen.getByLabelText("Amount (PKR)"), "10");
    await user.click(screen.getByRole("button", { name: "Record donation" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Donor not found");
    expect(alert.textContent).toContain("DONOR_NOT_FOUND");
  });
});

describe("donations page: cancel (edit_donations)", () => {
  it("asks for confirmation inside the page, then POSTs the reason and updates the row", async () => {
    const confirmSpy = vi.fn();
    vi.stubGlobal("confirm", confirmSpy);
    await openDonations(USERS.admin, {
      "POST /api/donations/10/cancel": () => json(200, { ...CASH, status: "void", void_reason: "entered twice" }),
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Cancel donation #10" }));
    expect(callsTo("POST /api/donations/10/cancel")).toHaveLength(0); // asking is not cancelling

    const dialog = within(screen.getByRole("group", { name: "Confirm cancelling donation #10" }));
    expect(dialog.getByRole("button", { name: "Confirm cancel" }).disabled).toBe(true); // reason required
    await user.type(dialog.getByLabelText("Reason"), "entered twice");
    await user.click(dialog.getByRole("button", { name: "Confirm cancel" }));

    expect((await screen.findByRole("status")).textContent).toContain("Donation #10 cancelled.");
    expect(JSON.parse(callsTo("POST /api/donations/10/cancel")[0][1].body)).toEqual({ reason: "entered twice" });
    expect(within(donationRow(10)).getByText(/void/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel donation #10" })).toBeNull();
    expect(confirmSpy).not.toHaveBeenCalled(); // no browser dialog
  });

  it("Keep donation closes the confirmation without calling the API", async () => {
    await openDonations();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Cancel donation #10" }));
    await user.click(screen.getByRole("button", { name: "Keep donation" }));
    expect(screen.queryByRole("group", { name: "Confirm cancelling donation #10" })).toBeNull();
    expect(callsTo("POST /api/donations/10/cancel")).toHaveLength(0);
  });

  it("409: shows the server's message and keeps the row as it was", async () => {
    await openDonations(USERS.admin, {
      "POST /api/donations/10/cancel": () => apiError(409, "INVALID_TRANSITION", "Donation is already void"),
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Cancel donation #10" }));
    await user.type(screen.getByLabelText("Reason"), "x");
    await user.click(screen.getByRole("button", { name: "Confirm cancel" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Conflict");
    expect(alert.textContent).toContain("Donation is already void");
    expect(within(donationRow(10)).getByText("recorded")).toBeTruthy();
  });

  it("403 on cancel shows the message in place", async () => {
    await openDonations(USERS.admin, {
      "POST /api/donations/10/cancel": () => apiError(403, "FORBIDDEN", "You do not have permission to do this"),
    });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Cancel donation #10" }));
    await user.type(screen.getByLabelText("Reason"), "x");
    await user.click(screen.getByRole("button", { name: "Confirm cancel" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Your role does not allow this action.");
    expect(screen.getByRole("cell", { name: "#10" })).toBeTruthy();
  });

  it("offers cancel only on recorded donations", async () => {
    await openDonations();
    expect(screen.getByRole("button", { name: "Cancel donation #11" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel donation #12" })).toBeNull();
  });
});

describe("donations page: role views", () => {
  it.each(["warehouse", "auditor"])("%s sees a read-only list: no forms and no cancel buttons", async (role) => {
    await openDonations(USERS[role]);
    expect(screen.getByRole("cell", { name: "#10" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Create donor" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Record donation" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Cancel donation/ })).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByRole("link", { name: "Donations" }).getAttribute("href")).toBe("/donations");
  });

  it("admin sees both forms and the cancel buttons", async () => {
    await openDonations(USERS.admin);
    expect(screen.getByRole("button", { name: "Create donor" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Record donation" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel donation #10" })).toBeTruthy();
  });

  it("field gets the 403 page, no API call and no menu link", async () => {
    signedInAs(USERS.field, baseRoutes());
    renderApp("/donations");
    expect(await screen.findByText(/403 - Forbidden/)).toBeTruthy();
    expect(callsTo("GET /api/donors")).toHaveLength(0);
    expect(callsTo("GET /api/donations")).toHaveLength(0);
    expect(screen.queryByRole("link", { name: "Donations" })).toBeNull();
  });
});
