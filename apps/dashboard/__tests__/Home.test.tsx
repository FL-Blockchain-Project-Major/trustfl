/**
 * @jest-environment node
 */
import { NextRequest } from "next/server";
import { middleware } from "../middleware";
import { signSessionToken, SESSION_COOKIE_NAME } from "../libs/auth";

describe("Dashboard Auth Middleware (S1)", () => {
  const ORIG_ENV = process.env;

  beforeEach(() => {
    process.env = { ...ORIG_ENV, DASHBOARD_ACCESS_KEY: "test-secret-key" };
  });

  afterAll(() => {
    process.env = ORIG_ENV;
  });

  it.each(["/rounds", "/models", "/security", "/clients", "/"])(
    "redirects unauthenticated request to %s to /login",
    async (path) => {
      const req = new NextRequest(`http://localhost:3000${path}`);
      const res = await middleware(req);
      expect(res.status).toBe(307);
      expect(res.headers.get("location")).toContain("/login");
    },
  );

  it("allows unauthenticated request to /login", async () => {
    const req = new NextRequest("http://localhost:3000/login");
    const res = await middleware(req);
    expect(res.status).toBe(200);
  });

  it("allows authenticated request with valid session cookie", async () => {
    const token = signSessionToken("test-secret-key");
    const req = new NextRequest("http://localhost:3000/rounds", {
      headers: {
        cookie: `${SESSION_COOKIE_NAME}=${token}`,
      },
    });
    const res = await middleware(req);
    expect(res.status).toBe(200);
  });

  it("returns 401 JSON for unauthenticated /api/ requests instead of redirecting", async () => {
    const req = new NextRequest("http://localhost:3000/api/dashboard/federations/");
    const res = await middleware(req);
    expect(res.status).toBe(401);
    const body = await res.json();
    expect(body).toEqual({ detail: "Unauthorized" });
  });
});
