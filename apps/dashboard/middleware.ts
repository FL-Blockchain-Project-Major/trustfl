import { NextRequest, NextResponse } from "next/server";
import { OIDC_SESSION_COOKIE_NAME, checkOidcSession } from "./libs/oidc";

const SESSION_COOKIE_NAME = "trustfl_dashboard_session";

function isProductionEnv(): boolean {
  return (
    process.env.NODE_ENV === "production" ||
    process.env.ENVIRONMENT?.toLowerCase() === "production"
  );
}

async function verifySessionTokenEdge(
  token: string,
  secret: string,
  nowMs: number = Date.now(),
): Promise<boolean> {
  if (!token || !secret) {
    return false;
  }
  const parts = token.split(".");
  if (parts.length !== 3 || parts[0] !== "v1") {
    return false;
  }
  const expiresAt = Number(parts[1]);
  if (!Number.isFinite(expiresAt) || expiresAt <= nowMs) {
    return false;
  }

  const enc = new TextEncoder();
  const rootKey = await globalThis.crypto.subtle.importKey(
    "raw",
    enc.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const derivedRaw = await globalThis.crypto.subtle.sign(
    "HMAC",
    rootKey,
    enc.encode("trustfl-dashboard-session-v1"),
  );
  const signingKey = await globalThis.crypto.subtle.importKey(
    "raw",
    derivedRaw,
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const expectedBuf = await globalThis.crypto.subtle.sign(
    "HMAC",
    signingKey,
    enc.encode(`${parts[0]}.${parts[1]}`),
  );
  const expectedHex = Array.from(new Uint8Array(expectedBuf))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");

  if (parts[2].length !== expectedHex.length) {
    return false;
  }
  let diff = 0;
  for (let i = 0; i < expectedHex.length; i++) {
    diff |= parts[2].charCodeAt(i) ^ expectedHex.charCodeAt(i);
  }
  return diff === 0;
}

export function buildCsp(nonce: string, isDev: boolean = process.env.NODE_ENV === "development"): string {
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

function escapeHtmlAttr(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function generateNonce(): string {
  return btoa(globalThis.crypto.randomUUID());
}

export async function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;

  // Per-request nonce: Next.js reads it from the request CSP header and applies it to its own scripts.
  const nonce = generateNonce();
  const csp = buildCsp(nonce);
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", csp);

  const withCsp = (response: NextResponse): NextResponse => {
    response.headers.set("Content-Security-Policy", csp);
    return response;
  };
  const next = (): NextResponse =>
    withCsp(NextResponse.next({ request: { headers: requestHeaders } }));
  const unauthorized = (): NextResponse =>
    withCsp(NextResponse.json({ detail: "Unauthorized" }, { status: 401 }));
  const toLogin = (): NextResponse =>
    withCsp(NextResponse.redirect(new URL("/login", request.url)));

  if (
    pathname === "/login" ||
    pathname.startsWith("/api/dashboard/session") ||
    pathname.startsWith("/api/auth/oidc/") ||
    pathname.startsWith("/_next") ||
    pathname === "/favicon.ico"
  ) {
    return next();
  }

  const dashboardKey = process.env.DASHBOARD_ACCESS_KEY?.trim() || "";
  if (dashboardKey) {
    const sessionCookie = request.cookies.get(SESSION_COOKIE_NAME)?.value || "";
    if (await verifySessionTokenEdge(sessionCookie, dashboardKey)) {
      return next();
    }
  } else if (!isProductionEnv() && process.env.ALLOW_UNAUTHENTICATED_DASHBOARD === "true") {
    return next();
  }

  // Google sign-in: the API validates the session (signature, expiry, revocation, role).
  const oidcCookie = request.cookies.get(OIDC_SESSION_COOKIE_NAME)?.value || "";
  if (oidcCookie) {
    const oidcResult = await checkOidcSession(oidcCookie);
    if (oidcResult.status === "ok") {
      return next();
    }
    if (oidcResult.status === "rate_limited") {
      if (pathname.startsWith("/api/")) {
        return withCsp(
          NextResponse.json(
            { detail: "Too many requests. Please wait a moment and try again." },
            { status: 429, headers: { "Retry-After": "5" } },
          ),
        );
      }
      return withCsp(
        new NextResponse(
          `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Too many requests · TrustFL</title></head><body style="margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f4f7fb;color:#10233f;font-family:system-ui,-apple-system,sans-serif;padding:24px"><main style="max-width:420px;width:100%;background:#fff;border:1px solid #e1eaf3;border-radius:16px;padding:32px;box-shadow:0 12px 32px rgba(16,35,63,0.06);text-align:center"><h1 style="margin:0 0 8px;font-size:20px">Too many requests</h1><p style="margin:0 0 20px;color:#64748b;font-size:14px;line-height:1.5">You are refreshing too quickly. Please wait a few seconds and try again — you have not been signed out.</p><a href="${escapeHtmlAttr(pathname)}" style="display:inline-block;background:#2675d8;color:#fff;text-decoration:none;font-size:14px;font-weight:600;padding:10px 18px;border-radius:8px">Try again</a></main></body></html>`,
          {
            status: 429,
            headers: {
              "content-type": "text/html; charset=utf-8",
              "Retry-After": "5",
            },
          },
        ),
      );
    }
  }

  if (pathname.startsWith("/api/")) {
    return unauthorized();
  }
  return toLogin();
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
