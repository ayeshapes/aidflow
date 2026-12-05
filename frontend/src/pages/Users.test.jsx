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

const ROWS = [USERS.admin, USERS.warehouse, USERS.field];
const listRoute = (items = ROWS, extra) => () => json(200, page(items, extra));

async function openUsers(routes = {}) {
  signedInAs(USERS.admin, { "GET /api/users": listRoute(), ...routes });
  renderApp("/users");
  await screen.findByRole("cell", { name: "walt" });
}
const rowOf = (name) => screen.getByRole("cell", { name }).closest("tr");

describe("users list", () => {
  it("loads from GET /api/users with the token and shows each user", async () => {
    await openUsers();
    const [url, options] = callsTo("GET /api/users")[0];
    expect(url).toBe("/api/users?page=1&page_size=20");
    expect(options.headers.Authorization).toBe("Bearer tok");
    expect(screen.getByRole("cell", { name: "fiona" })).toBeTruthy();
    expect(screen.getByText(/Page 1 of 1 \(3 users\)/)).toBeTruthy();
  });

  it("paginates with the server: Next and Previous request the right page", async () => {
    const seen = [];
    signedInAs(USERS.admin, {
      "GET /api/users": (_o, url) => {
        const n = Number(new URL(url, "https://x").searchParams.get("page"));
        seen.push(n);
        return json(200, { items: [n === 1 ? USERS.admin : USERS.warehouse], total: 45, page: n, page_size: 20 });
      },
    });
    renderApp("/users");
    const user = userEvent.setup();
    expect(await screen.findByText(/Page 1 of 3 \(45 users\)/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Previous" }).disabled).toBe(true);

    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText(/Page 2 of 3/)).toBeTruthy();
    expect(screen.getByRole("cell", { name: "walt" })).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText(/Page 3 of 3/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Next" }).disabled).toBe(true);

    await user.click(screen.getByRole("button", { name: "Previous" }));
    await screen.findByText(/Page 2 of 3/);
    expect(seen).toEqual([1, 2, 3, 2]);
  });

  it("shows the 403 page when the server refuses the list", async () => {
    signedInAs(USERS.admin, { "GET /api/users": () => apiError(403, "FORBIDDEN", "You do not have permission to do this") });
    renderApp("/users");
    expect(await screen.findByText(/403 - Forbidden/)).toBeTruthy();
  });

  it("shows the backend message when the list fails", async () => {
    signedInAs(USERS.admin, { "GET /api/users": () => apiError(422, "VALIDATION_ERROR", "Validation failed: page_size: too big") });
    renderApp("/users");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Validation failed: page_size: too big");
    expect(alert.textContent).toContain("Check your input");
  });
});

describe("create user", () => {
  async function fillAndSubmit(user, { username = "newbie", password = "a-long-password-1", role } = {}) {
    await user.type(screen.getByLabelText("New username"), username);
    await user.type(screen.getByLabelText("Initial password"), password);
    if (role) await user.selectOptions(screen.getByLabelText("New user's role"), role);
    await user.click(screen.getByRole("button", { name: "Create user" }));
  }

  it("POSTs username, password and role, confirms, clears the form and refreshes the list", async () => {
    let created = false;
    const NEWBIE = { ...USERS.field, id: 9, username: "newbie", role: "warehouse" };
    await openUsers({
      "POST /api/users": () => ((created = true), json(201, NEWBIE)),
      "GET /api/users": () => json(200, page(created ? [...ROWS, NEWBIE] : ROWS)),
    });
    await fillAndSubmit(userEvent.setup(), { role: "warehouse" });

    expect((await screen.findByRole("status")).textContent).toContain("User newbie created.");
    expect(JSON.parse(callsTo("POST /api/users")[0][1].body)).toEqual({
      username: "newbie",
      password: "a-long-password-1",
      role: "warehouse",
    });
    expect(await screen.findByRole("cell", { name: "newbie" })).toBeTruthy();
    expect(screen.getByLabelText("New username").value).toBe("");
    expect(screen.getByLabelText("Initial password").value).toBe("");
  });

  it("409: shows the duplicate-username message and keeps the username for correction", async () => {
    await openUsers({ "POST /api/users": () => apiError(409, "USERNAME_TAKEN", "That username is already taken") });
    await fillAndSubmit(userEvent.setup(), { username: "walt" });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Conflict");
    expect(alert.textContent).toContain("That username is already taken");
    expect(alert.textContent).toContain("USERNAME_TAKEN");
    expect(screen.getByLabelText("New username").value).toBe("walt");
    expect(screen.getByLabelText("Initial password").value).toBe(""); // never kept after sending
  });

  it("422: shows the validation message from the server", async () => {
    await openUsers({
      "POST /api/users": () =>
        apiError(422, "VALIDATION_ERROR", "Validation failed: body.password: Value error, Password must be at least 12 characters"),
    });
    await fillAndSubmit(userEvent.setup(), { password: "short" });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Check your input");
    expect(alert.textContent).toContain("Password must be at least 12 characters");
  });

  it("403: says the role does not allow it", async () => {
    await openUsers({ "POST /api/users": () => apiError(403, "FORBIDDEN", "You do not have permission to do this") });
    await fillAndSubmit(userEvent.setup());
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Not allowed");
    expect(alert.textContent).toContain("Your role does not allow this action.");
  });

  it("429: shows Retry-After", async () => {
    await openUsers({ "POST /api/users": () => apiError(429, "RATE_LIMITED", "Slow down", { "Retry-After": "12" }) });
    await fillAndSubmit(userEvent.setup());
    expect((await screen.findByRole("alert")).textContent).toContain("Try again in 12 seconds.");
  });

  it("401: ends the session and returns to /login", async () => {
    await openUsers({ "POST /api/users": () => apiError(401, "UNAUTHORIZED", "Not authenticated") });
    await fillAndSubmit(userEvent.setup());
    expect(await screen.findByRole("heading", { name: /sign in/i })).toBeTruthy();
    expect(sessionStorage.getItem("aidflow.token")).toBeNull();
  });

  it("defaults a new user to the least-privileged role", async () => {
    await openUsers();
    expect(screen.getByLabelText("New user's role").value).toBe("auditor");
  });
});

describe("change role", () => {
  it("PATCHes only after Save role, then shows the role the server returned", async () => {
    await openUsers({ "PATCH /api/users/2/role": () => json(200, { ...USERS.warehouse, role: "field" }) });
    const user = userEvent.setup();
    const save = screen.getByRole("button", { name: "Save role for walt" });
    expect(save.disabled).toBe(true); // nothing chosen yet

    await user.selectOptions(screen.getByLabelText("Role for walt"), "field");
    expect(callsTo("PATCH /api/users/2/role")).toHaveLength(0); // picking is not saving
    await user.click(save);

    expect((await screen.findByRole("status")).textContent).toContain("walt is now field.");
    expect(JSON.parse(callsTo("PATCH /api/users/2/role")[0][1].body)).toEqual({ role: "field" });
    expect(within(rowOf("walt")).getAllByRole("cell")[2].textContent).toBe("field");
    expect(screen.getByRole("button", { name: "Save role for walt" }).disabled).toBe(true);
  });

  it("409: shows the server's message and leaves the table as it was", async () => {
    await openUsers({
      "PATCH /api/users/2/role": () => apiError(409, "SELF_CHANGE_FORBIDDEN", "You cannot change your own role"),
    });
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Role for walt"), "auditor");
    await user.click(screen.getByRole("button", { name: "Save role for walt" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("You cannot change your own role");
    expect(within(rowOf("walt")).getAllByRole("cell")[2].textContent).toBe("warehouse");
  });

  it("404: shows the backend message", async () => {
    await openUsers({ "PATCH /api/users/2/role": () => apiError(404, "USER_NOT_FOUND", "User not found") });
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Role for walt"), "auditor");
    await user.click(screen.getByRole("button", { name: "Save role for walt" }));
    expect((await screen.findByRole("alert")).textContent).toContain("User not found");
  });

  it("offers exactly the four backend roles", async () => {
    await openUsers();
    const options = within(screen.getByLabelText("Role for walt")).getAllByRole("option").map((o) => o.value);
    expect(options).toEqual(["admin", "warehouse", "field", "auditor"]);
  });
});

describe("activate / deactivate", () => {
  it("deactivates with POST /users/{id}/deactivate and updates the row", async () => {
    await openUsers({ "POST /api/users/2/deactivate": () => json(200, { ...USERS.warehouse, is_active: false }) });
    await userEvent.setup().click(screen.getByRole("button", { name: "Deactivate walt" }));
    expect((await screen.findByRole("status")).textContent).toContain("walt deactivated.");
    expect(within(rowOf("walt")).getByText("Deactivated")).toBeTruthy();
    expect(callsTo("POST /api/users/2/deactivate")[0][1].body).toBeUndefined();
  });

  it("activates a deactivated user with POST /users/{id}/activate", async () => {
    const off = { ...USERS.field, is_active: false };
    await openUsers({
      "GET /api/users": listRoute([USERS.admin, USERS.warehouse, off]),
      "POST /api/users/3/activate": () => json(200, USERS.field),
    });
    await userEvent.setup().click(screen.getByRole("button", { name: "Activate fiona" }));
    expect((await screen.findByRole("status")).textContent).toContain("fiona activated.");
    expect(within(rowOf("fiona")).getByText("Active")).toBeTruthy();
  });

  it("409: shows the server's refusal", async () => {
    await openUsers({
      "POST /api/users/2/deactivate": () => apiError(409, "SELF_CHANGE_FORBIDDEN", "You cannot deactivate your own account"),
    });
    await userEvent.setup().click(screen.getByRole("button", { name: "Deactivate walt" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Conflict");
    expect(alert.textContent).toContain("You cannot deactivate your own account");
  });

  it("403 on an action shows the message in place instead of replacing the page", async () => {
    await openUsers({ "POST /api/users/2/deactivate": () => apiError(403, "FORBIDDEN", "You do not have permission to do this") });
    await userEvent.setup().click(screen.getByRole("button", { name: "Deactivate walt" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Your role does not allow this action.");
    expect(screen.getByRole("cell", { name: "walt" })).toBeTruthy();
  });

  it("429 on an action shows Retry-After", async () => {
    await openUsers({ "POST /api/users/2/deactivate": () => apiError(429, "RATE_LIMITED", "Slow down", { "Retry-After": "3" }) });
    await userEvent.setup().click(screen.getByRole("button", { name: "Deactivate walt" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Try again in 3 seconds.");
  });

  it("does not offer role or status changes on your own account", async () => {
    await openUsers();
    expect(screen.getByRole("button", { name: "Deactivate alice" }).disabled).toBe(true);
    expect(screen.getByLabelText("Role for alice").disabled).toBe(true);
    expect(screen.getByRole("button", { name: "Deactivate walt" }).disabled).toBe(false);
  });
});
