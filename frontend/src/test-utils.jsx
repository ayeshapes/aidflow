// Shared helpers for page tests: a fake fetch (the only thing mocked; every
// page still goes through api/client.js) and a renderer with router + auth.
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import App from "./App.jsx";
import { AuthProvider } from "./auth/AuthContext.jsx";

export const USERS = {
  admin: { id: 1, username: "alice", role: "admin", is_active: true, created_at: "2026-01-01T00:00:00Z" },
  warehouse: { id: 2, username: "walt", role: "warehouse", is_active: true, created_at: "2026-01-02T00:00:00Z" },
  field: { id: 3, username: "fiona", role: "field", is_active: true, created_at: "2026-01-03T00:00:00Z" },
  auditor: { id: 4, username: "audrey", role: "auditor", is_active: true, created_at: "2026-01-04T00:00:00Z" },
};

export const json = (status, body, headers = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

export const apiError = (status, code, message, headers) =>
  json(status, { error: { code, message } }, headers);

export const page = (items, extra = {}) => ({ items, total: items.length, page: 1, page_size: 20, ...extra });

// routes maps "METHOD /path" (query string ignored) to a response factory.
// Anything not listed answers 500 UNMOCKED so a stray call is noticed.
export function mockApi(routes) {
  fetch.mockImplementation(async (url, options = {}) => {
    const key = `${options.method ?? "GET"} ${url.split("?")[0]}`;
    const handler = routes[key];
    return handler ? handler(options, url) : apiError(500, "UNMOCKED", `no mock for ${key}`);
  });
}

export const callsTo = (key) =>
  fetch.mock.calls.filter(([url, o]) => `${o?.method ?? "GET"} ${url.split("?")[0]}` === key);

export function renderApp(path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>
  );
}

// Starts a test already signed in as `account` (token restored from sessionStorage).
export function signedInAs(account, routes = {}) {
  sessionStorage.setItem("aidflow.token", "tok");
  mockApi({
    "GET /api/auth/me": () => json(200, account),
    "GET /api/health": () => json(200, { status: "ok", db: true }),
    ...routes,
  });
}

export function resetBrowserState() {
  sessionStorage.clear();
  vi.stubGlobal("fetch", vi.fn());
}
