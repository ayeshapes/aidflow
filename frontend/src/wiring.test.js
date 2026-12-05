// Structural checks: the rules from ticket I-01 that are about how the code is
// wired rather than what one page shows.
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import viteConfig from "../vite.config.js";

const here = dirname(fileURLToPath(import.meta.url));

function sourceFiles(dir = here) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) return sourceFiles(full);
    return /\.(jsx?|mjs)$/.test(entry.name) && !/\.test\.|test-utils/.test(entry.name) ? [full] : [];
  });
}

// Comments may talk about storage; only code counts.
const code = (file) =>
  readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:])\/\/.*$/gm, "$1");
const rel = (file) => relative(here, file).replaceAll("\\", "/");

describe("all API traffic goes through api/client.js", () => {
  it("only client.js calls fetch / XMLHttpRequest, and it only talks to /api", () => {
    const offenders = sourceFiles()
      .filter((f) => rel(f) !== "api/client.js")
      .filter((f) => /\bfetch\s*\(|XMLHttpRequest|axios|sendBeacon|new WebSocket/.test(code(f)))
      .map(rel);
    expect(offenders).toEqual([]);
    expect(code(join(here, "api/client.js"))).toMatch(/fetch\(`\/api\$\{path\}`/);
  });

  it("no page ships sample data: users, health and auth all come from apiFetch", () => {
    for (const page of ["pages/Users.jsx", "pages/Health.jsx", "auth/AuthContext.jsx"]) {
      expect(code(join(here, page)), page).toMatch(/apiFetch\(/);
    }
    expect(code(join(here, "pages/Dashboard.jsx"))).toMatch(/<Health \/>/); // the dashboard's data is the health check
    const sample = sourceFiles().filter((f) => /\b(mockUsers|sampleUsers|fakeUsers|MOCK_|DUMMY_)\w*/.test(code(f)));
    expect(sample.map(rel)).toEqual([]);
  });
});

describe("the token is not stored anywhere new", () => {
  it("only AuthContext touches storage, and only sessionStorage", () => {
    const users = sourceFiles()
      .filter((f) => /localStorage|sessionStorage|indexedDB|document\.cookie|caches\./.test(code(f)))
      .map(rel);
    expect(users).toEqual(["auth/AuthContext.jsx"]);
    expect(code(join(here, "auth/AuthContext.jsx"))).not.toMatch(/localStorage|indexedDB|document\.cookie/);
  });
});

describe("Vite dev server (reached directly on :5173)", () => {
  const server = viteConfig.server;

  it("proxies /api to the backend service, so the browser stays on one origin", () => {
    expect(server.proxy["/api"].target).toMatch(/^http:\/\/(backend:8000|.+)$/);
    expect(server.proxy["/api"].changeOrigin).toBe(true);
  });

  it("leaves HMR on the page's own host and port, so it works behind nginx at https://localhost", () => {
    // With no server.hmr override the browser opens wss://<page host>/ (port 443),
    // which nginx forwards to Vite and the CSP's connect-src wss://$host allows.
    // Pointing HMR at :5173 would bypass nginx and be blocked by that CSP.
    expect(server.hmr).toBeUndefined();
  });
});

const confPath = join(here, "../../nginx/aidflow.conf");
// The frontend container only mounts ./frontend, so this runs from a full checkout.
describe.skipIf(!existsSync(confPath))("nginx (https://localhost) vs what the app needs", () => {
  const conf = existsSync(confPath) ? readFileSync(confPath, "utf8") : "";
  const block = (opener) => {
    const start = conf.indexOf(opener);
    expect(start, `${opener} not found`).toBeGreaterThan(-1);
    return conf.slice(start, conf.indexOf("\n    }\n", start));
  };
  const csp = (b) => /Content-Security-Policy "([^"]*)"/.exec(b)?.[1] ?? "";
  const directive = (policy, name) =>
    (policy.split(";").map((d) => d.trim()).find((d) => d.startsWith(`${name} `)) ?? "").split(/\s+/).slice(1);

  it("serves the app with a CSP that allows its scripts, styles, same-origin API calls and HMR socket", () => {
    const policy = csp(block("location / {"));
    expect(directive(policy, "script-src")).toEqual(expect.arrayContaining(["'self'", "'unsafe-inline'"])); // Vite dev preamble
    expect(directive(policy, "style-src")).toEqual(expect.arrayContaining(["'self'", "'unsafe-inline'"]));
    expect(directive(policy, "connect-src")).toEqual(expect.arrayContaining(["'self'", "wss://$host"]));
    expect(directive(policy, "frame-ancestors")).toEqual(["'none'"]);
    expect(policy).not.toMatch(/https?:\/\/(?!\$)/); // no third-party origin
  });

  it("passes websocket upgrades to the frontend for hot reload", () => {
    const b = block("location / {");
    expect(b).toContain("proxy_set_header Upgrade");
    expect(b).toContain("$frontend_upstream");
  });

  it("sends /api/ straight to the backend (the Vite proxy is not in this path)", () => {
    const b = block("location /api/ {");
    expect(b).toContain("proxy_pass $backend_upstream");
    expect(directive(csp(b), "default-src")).toEqual(["'none'"]);
  });
});
