/**
 * @jest-environment node
 */
import { NextRequest } from "next/server";
import { buildCsp, middleware } from "../middleware";

describe("dashboard CSP (nonce based)", () => {
  const OLD_ENV = process.env;
  beforeEach(() => {
    process.env = { ...OLD_ENV, DASHBOARD_ACCESS_KEY: "test-dashboard-key" };
  });
  afterEach(() => {
    process.env = OLD_ENV;
  });

  it("buildCsp allows only the nonce for scripts and never unsafe-inline scripts", () => {
    const csp = buildCsp("abc123", false);
    expect(csp).toContain("script-src 'self' 'nonce-abc123' 'strict-dynamic'");
    expect(csp).not.toMatch(/script-src[^;]*'unsafe-inline'/);
    expect(csp).not.toMatch(/script-src[^;]*'unsafe-eval'/);
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("object-src 'none'");
  });

  it("allows unsafe-eval only in development", () => {
    expect(buildCsp("n", true)).toMatch(/script-src[^;]*'unsafe-eval'/);
  });

  it("sets a fresh nonce CSP on the login page and forwards it to Next.js", async () => {
    const first = await middleware(new NextRequest("http://localhost:3000/login"));
    const second = await middleware(new NextRequest("http://localhost:3000/login"));
    const cspA = first.headers.get("Content-Security-Policy") || "";
    const cspB = second.headers.get("Content-Security-Policy") || "";
    expect(cspA).toMatch(/'nonce-[A-Za-z0-9+/=]+'/);
    expect(cspA).not.toEqual(cspB);
  });

  it("keeps the CSP on 401 API responses and login redirects", async () => {
    const api = await middleware(new NextRequest("http://localhost:3000/api/dashboard/federations"));
    expect(api.status).toBe(401);
    expect(api.headers.get("Content-Security-Policy")).toContain("nonce-");
    const page = await middleware(new NextRequest("http://localhost:3000/rounds"));
    expect(page.status).toBe(307);
    expect(page.headers.get("location")).toContain("/login");
    expect(page.headers.get("Content-Security-Policy")).toContain("nonce-");
  });
});
