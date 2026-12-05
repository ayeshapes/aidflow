// @vitest-environment jsdom
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setToken } from "../api/client.js";
import { USERS, apiError, callsTo, json, mockApi, page, renderApp, resetBrowserState, signedInAs } from "../test-utils.jsx";

beforeEach(() => {
  setToken(null);
  resetBrowserState();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("dashboard", () => {
  it("shows the health check result from the real endpoint and the role", async () => {
    signedInAs(USERS.admin);
    renderApp("/");
    expect(await screen.findByText("Welcome, alice")).toBeTruthy();
    expect(screen.getByText("admin")).toBeTruthy();
    expect(await screen.findByText("Backend is healthy")).toBeTruthy();
    expect(screen.getByText(/database: connected/)).toBeTruthy();
    expect(callsTo("GET /api/health")).toHaveLength(1);
  });

  it("shows the backend's message when the health check fails (503)", async () => {
    signedInAs(USERS.admin, { "GET /api/health": () => apiError(503, "DB_UNAVAILABLE", "Database is not reachable") });
    renderApp("/");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Server error");
    expect(alert.textContent).toContain("Database is not reachable");
    expect(alert.textContent).toContain("DB_UNAVAILABLE");
  });

  it("offers an admin the Users page, in the page and in the menu", async () => {
    signedInAs(USERS.admin);
    renderApp("/");
    const main = within(await screen.findByRole("main"));
    expect(main.getByRole("link", { name: "Manage users" }).getAttribute("href")).toBe("/users");
    expect(screen.getByRole("link", { name: "Users" }).getAttribute("href")).toBe("/users");
  });

  it.each(["warehouse", "field", "auditor"])("offers no admin links to the %s role", async (role) => {
    signedInAs(USERS[role]);
    renderApp("/");
    expect(await screen.findByText(`Welcome, ${USERS[role].username}`)).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Users" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Manage users" })).toBeNull();
  });

  it("offers field only the Inventory page", async () => {
    signedInAs(USERS.field);
    renderApp("/");
    expect(await screen.findByText(`Welcome, ${USERS.field.username}`)).toBeTruthy();
    const main = within(await screen.findByRole("main"));
    expect(main.getByRole("link", { name: "Inventory" }).getAttribute("href")).toBe("/inventory");
    expect(screen.queryByRole("link", { name: "Purchases and receipts" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Suppliers" })).toBeNull();
  });

  it.each(["warehouse", "auditor"])("offers the %s role its Donations and Suppliers pages", async (role) => {
    signedInAs(USERS[role]);
    renderApp("/");
    const main = within(await screen.findByRole("main"));
    expect(main.getByRole("link", { name: "Donors and donations" }).getAttribute("href")).toBe("/donations");
    expect(main.getByRole("link", { name: "Suppliers" }).getAttribute("href")).toBe("/suppliers");
  });

  it("shows no chart or table, only the status and links", async () => {
    signedInAs(USERS.admin);
    renderApp("/");
    await screen.findByText("Backend is healthy");
    expect(document.querySelector("canvas, svg, table")).toBeNull();
  });
});

describe("route guards follow permissions.js", () => {
  it.each(["warehouse", "field", "auditor"])("%s opening /users gets the 403 page and no API call", async (role) => {
    signedInAs(USERS[role]);
    renderApp("/users");
    expect(await screen.findByText(/403 - Forbidden/)).toBeTruthy();
    expect(screen.getByText(new RegExp(`Your role \\(${role}\\)`))).toBeTruthy();
    expect(callsTo("GET /api/users")).toHaveLength(0);
  });

  it("an admin opening /users gets the page", async () => {
    signedInAs(USERS.admin, { "GET /api/users": () => json(200, page([USERS.admin])) });
    renderApp("/users");
    expect(await screen.findByRole("heading", { name: "Users" })).toBeTruthy();
  });

  it("an unknown URL shows 404 inside the app for a logged-in user", async () => {
    signedInAs(USERS.admin);
    renderApp("/nope");
    expect(await screen.findByText(/404 - Page not found/)).toBeTruthy();
  });

  it("an anonymous visitor never reaches the dashboard or 404 page", async () => {
    mockApi({});
    renderApp("/nope");
    expect(await screen.findByRole("heading", { name: /sign in/i })).toBeTruthy();
  });
});
