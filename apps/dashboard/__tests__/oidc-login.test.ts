/**
 * @jest-environment node
 */
import { NextRequest } from "next/server";
import { GET as proxyGet } from "../app/api/dashboard/[...path]/route";
import { DELETE as clearSession } from "../app/api/dashboard/session/route";
import { GET as oidcLogin } from "../app/api/auth/oidc/login/route";
import { GET as oidcStatus } from "../app/api/auth/oidc/status/route";
import { middleware } from "../middleware";
import { oidcLoginUrl, verifyOidcSession } from "../libs/oidc";

const GOOD = "good.session-token_1";
const BAD = "bad.session-token_2";

describe("dashboard Google sign-in", () => {
  const ORIGINAL_ENV = process.env;
  const originalFetch = global.fetch;
  let apiCalls: { url: string; cookie: string | null; method: string }[];

  beforeEach(() => {
    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "production",
      DASHBOARD_ACCESS_KEY: "dashboard-key",
      API_READ_KEY: "backend-read-key",
      INTERNAL_API_URL: "http://api.internal:8000",
    };
    apiCalls = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      apiCalls.push({ url, cookie: headers.get("cookie"), method: init?.method || "GET" });
      if (url.endsWith("/auth/oidc/session")) {
        return headers.get("cookie") === `trustfl_oidc_session=${GOOD}`
          ? new Response(JSON.stringify({ email: "a@example.com", role: "admin" }), { status: 200 })
          : new Response(JSON.stringify({ detail: "No OIDC session" }), { status: 401 });
      }
      if (url.endsWith("/auth/oidc/logout")) {
        return new Response(JSON.stringify({ status: "logged_out" }), { status: 200 });
      }
      return new Response(JSON.stringify({ data: [] }), { status: 200, headers: { "content-type": "application/json" } });
    }) as unknown as typeof fetch;
  });

  afterEach(() => {
    process.env = ORIGINAL_ENV;
    global.fetch = originalFetch;
  });

  const req = (url: string, init: { cookie?: string; authorization?: string; method?: string } = {}) => {
    const headers = new Headers();
    if (init.cookie) headers.set("cookie", init.cookie);
    if (init.authorization) headers.set("authorization", init.authorization);
    return new NextRequest(url, { method: init.method || "GET", headers });
  };

  describe("libs/oidc", () => {
    it("accepts only absolute http(s) login URLs", () => {
      process.env.OIDC_LOGIN_URL = "http://localhost:8000/auth/oidc/login";
      expect(oidcLoginUrl()).toBe("http://localhost:8000/auth/oidc/login");
      for (const bad of ["", "javascript:alert(1)", "/relative", "not a url", "ftp://host/x"]) {
        process.env.OIDC_LOGIN_URL = bad;
        expect(oidcLoginUrl()).toBeNull();
      }
    });

    it("sends the cookie to the API and trusts only a 200 with email and role", async () => {
      expect(await verifyOidcSession(GOOD)).toEqual({ email: "a@example.com", role: "admin" });
      expect(apiCalls[0].url).toBe("http://api.internal:8000/auth/oidc/session");
      expect(apiCalls[0].cookie).toBe(`trustfl_oidc_session=${GOOD}`);
      expect(await verifyOidcSession(BAD)).toBeNull();
    });

    it("never forwards a cookie value that could inject headers", async () => {
      expect(await verifyOidcSession("abc; other=1")).toBeNull();
      expect(await verifyOidcSession("abc\r\nX-Evil: 1")).toBeNull();
      expect(await verifyOidcSession("")).toBeNull();
      expect(apiCalls).toHaveLength(0);
    });

    it("treats an unreachable API or a malformed body as not signed in", async () => {
      global.fetch = jest.fn(async () => {
        throw new Error("connection refused");
      }) as unknown as typeof fetch;
      expect(await verifyOidcSession(GOOD)).toBeNull();
      global.fetch = jest.fn(async () => new Response(JSON.stringify({ email: 1 }), { status: 200 })) as unknown as typeof fetch;
      expect(await verifyOidcSession(GOOD)).toBeNull();
    });
  });

  describe("login and status routes", () => {
    it("redirects to the configured API login URL", async () => {
      process.env.OIDC_LOGIN_URL = "http://localhost:8000/auth/oidc/login";
      const res = await oidcLogin();
      expect(res.status).toBe(302);
      expect(res.headers.get("location")).toBe("http://localhost:8000/auth/oidc/login");
    });

    it("returns 404 when Google sign-in is not configured", async () => {
      delete process.env.OIDC_LOGIN_URL;
      expect((await oidcLogin()).status).toBe(404);
    });

    it("reports availability at runtime and always answers 200", async () => {
      delete process.env.OIDC_LOGIN_URL;
      let res = await oidcStatus();
      expect(res.status).toBe(200);
      expect(await res.json()).toEqual({ enabled: false });
      process.env.OIDC_LOGIN_URL = "https://api.example.com/auth/oidc/login";
      res = await oidcStatus();
      expect(await res.json()).toEqual({ enabled: true });
    });
  });

  describe("middleware", () => {
    it("lets the login helper routes through without a session", async () => {
      const res = await middleware(req("http://localhost:3000/api/auth/oidc/status"));
      expect(res.status).toBe(200);
      expect(apiCalls).toHaveLength(0);
    });

    it("admits a valid Google session and sends an invalid one to /login", async () => {
      const ok = await middleware(req("http://localhost:3000/rounds", { cookie: `trustfl_oidc_session=${GOOD}` }));
      expect(ok.status).toBe(200);
      const bad = await middleware(req("http://localhost:3000/rounds", { cookie: `trustfl_oidc_session=${BAD}` }));
      expect(bad.status).toBe(307);
      expect(bad.headers.get("location")).toContain("/login");
      const api = await middleware(req("http://localhost:3000/api/dashboard/federations", { cookie: `trustfl_oidc_session=${BAD}` }));
      expect(api.status).toBe(401);
    });

    it("does not call the API for visitors without any cookie", async () => {
      const res = await middleware(req("http://localhost:3000/rounds"));
      expect(res.status).toBe(307);
      expect(apiCalls).toHaveLength(0);
    });
  });

  describe("dashboard proxy", () => {
    const get = (init: { cookie?: string; authorization?: string }) =>
      proxyGet(req("http://localhost:3000/api/dashboard/rounds", init), {
        params: Promise.resolve({ path: ["rounds"] }),
      });

    it("serves data to a valid Google session using the read key, not the user's cookie", async () => {
      const res = await get({ cookie: `trustfl_oidc_session=${GOOD}` });
      expect(res.status).toBe(200);
      const upstream = (global.fetch as jest.Mock).mock.calls.at(-1);
      expect(String(upstream[0])).toContain("/rounds");
      expect(new Headers(upstream[1].headers).get("authorization")).toBe("Bearer backend-read-key");
      expect(new Headers(upstream[1].headers).get("cookie")).toBeNull();
    });

    it("rejects an invalid Google session", async () => {
      expect((await get({ cookie: `trustfl_oidc_session=${BAD}` })).status).toBe(401);
    });

    it("keeps a wrong Bearer token rejected even when a valid Google cookie is present", async () => {
      const res = await get({ cookie: `trustfl_oidc_session=${GOOD}`, authorization: "Bearer wrong" });
      expect(res.status).toBe(401);
    });
  });

  describe("sign out", () => {
    it("revokes the Google session at the API and clears the cookie", async () => {
      const res = await clearSession(
        req("http://localhost:3000/api/dashboard/session", { cookie: `trustfl_oidc_session=${GOOD}`, method: "DELETE" }),
      );
      expect(res.status).toBe(200);
      expect(apiCalls.some((c) => c.url.endsWith("/auth/oidc/logout") && c.method === "POST")).toBe(true);
      expect(res.headers.get("set-cookie") || "").toContain("trustfl_oidc_session=;");
    });

    it("still works with no request object (key-based sessions)", async () => {
      expect((await clearSession()).status).toBe(200);
      expect(apiCalls).toHaveLength(0);
    });
  });

  describe("rate limiting (429)", () => {
    it("returns 429 instead of logging out when /auth/oidc/session is rate limited", async () => {
      global.fetch = jest.fn(async () => new Response(JSON.stringify({ detail: "Rate limit exceeded." }), { status: 429 })) as unknown as typeof fetch;

      const pageRes = await middleware(req("http://localhost:3000/", { cookie: `trustfl_oidc_session=${GOOD}` }));
      expect(pageRes.status).toBe(429);
      expect(pageRes.headers.get("location")).toBeNull();
      expect(await pageRes.text()).toContain("Too many requests");

      const apiRes = await middleware(req("http://localhost:3000/api/dashboard/federations", { cookie: `trustfl_oidc_session=${GOOD}` }));
      expect(apiRes.status).toBe(429);

      const proxyRes = await proxyGet(req("http://localhost:3000/api/dashboard/rounds", { cookie: `trustfl_oidc_session=${GOOD}` }), {
        params: Promise.resolve({ path: ["rounds"] }),
      });
      expect(proxyRes.status).toBe(429);
    });
  });
});
