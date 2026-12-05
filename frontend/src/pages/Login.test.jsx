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

async function submit(user, username = "alice", password = "correct-horse-battery") {
  await user.type(await screen.findByLabelText("Username"), username);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("login errors", () => {
  it("401: shows the backend message under an authentication title, no Retry-After", async () => {
    mockApi({ "POST /api/auth/login": () => apiError(401, "UNAUTHORIZED", "Invalid username or password") });
    renderApp("/login");
    await submit(userEvent.setup(), "alice", "wrong-password-123");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Authentication failed");
    expect(alert.textContent).toContain("Invalid username or password");
    expect(alert.textContent).not.toMatch(/try again in/i);
    // a wrong password is not an expired session
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("422: shows the validation message", async () => {
    mockApi({ "POST /api/auth/login": () => apiError(422, "VALIDATION_ERROR", "Validation failed: body.password: too long") });
    renderApp("/login");
    await submit(userEvent.setup());
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Check your input");
    expect(alert.textContent).toContain("Validation failed: body.password: too long");
  });

  it("429: shows the backend message and how long to wait (Retry-After)", async () => {
    mockApi({
      "POST /api/auth/login": () =>
        apiError(429, "RATE_LIMITED", "Too many login attempts. Try again later.", { "Retry-After": "45" }),
    });
    renderApp("/login");
    await submit(userEvent.setup());
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Too many requests");
    expect(alert.textContent).toContain("Too many login attempts. Try again later.");
    expect(alert.textContent).toContain("Try again in 45 seconds.");
    expect(sessionStorage.getItem("aidflow.token")).toBeNull();
  });

  it("5xx and unreachable server get their own titles", async () => {
    mockApi({ "POST /api/auth/login": () => apiError(500, "INTERNAL_ERROR", "Internal server error") });
    renderApp("/login");
    await submit(userEvent.setup());
    expect((await screen.findByRole("alert")).textContent).toContain("Server error");
  });
});

describe("session expiry", () => {
  it("a 401 while using the app returns to /login with an explanation, and clears the token", async () => {
    signedInAs(USERS.admin, { "GET /api/users": () => apiError(401, "UNAUTHORIZED", "Not authenticated") });
    renderApp("/users");
    expect(await screen.findByRole("heading", { name: /sign in/i })).toBeTruthy();
    expect(screen.getByRole("status").textContent).toMatch(/session has ended/i);
    expect(sessionStorage.getItem("aidflow.token")).toBeNull();
  });

  it("after expiry, signing in again returns to the page the person was on", async () => {
    signedInAs(USERS.admin, { "GET /api/users": () => apiError(401, "UNAUTHORIZED", "Not authenticated") });
    renderApp("/users");
    await screen.findByRole("heading", { name: /sign in/i });
    mockApi({
      "POST /api/auth/login": () => json(200, { access_token: "tok-2", token_type: "bearer", expires_in: 1800 }),
      "GET /api/auth/me": () => json(200, USERS.admin),
      "GET /api/users": () => json(200, page([USERS.admin, USERS.warehouse])),
    });
    await submit(userEvent.setup());
    expect(await screen.findByRole("cell", { name: "walt" })).toBeTruthy();
    expect(sessionStorage.getItem("aidflow.token")).toBe("tok-2");
  });

  it("a deliberate logout does not show the expiry notice", async () => {
    signedInAs(USERS.admin, { "POST /api/auth/logout": () => json(200, { message: "Logged out" }) });
    renderApp("/");
    await userEvent.setup().click(await screen.findByRole("button", { name: "Log out" }));
    await screen.findByRole("heading", { name: /sign in/i });
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("does not put the token anywhere except sessionStorage", async () => {
    const local = vi.spyOn(Storage.prototype, "setItem");
    mockApi({
      "POST /api/auth/login": () => json(200, { access_token: "tok-9", token_type: "bearer", expires_in: 1800 }),
      "GET /api/auth/me": () => json(200, USERS.admin),
      "GET /api/health": () => json(200, { status: "ok", db: true }),
    });
    renderApp("/login");
    await submit(userEvent.setup());
    await screen.findByText("Welcome, alice");
    expect(local.mock.calls).toEqual([["aidflow.token", "tok-9"]]);
    expect(window.localStorage.length).toBe(0);
    expect(document.cookie).toBe("");
    local.mockRestore();
  });
});
