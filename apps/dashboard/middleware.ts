import { NextRequest, NextResponse } from "next/server";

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

export async function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;

  if (
    pathname === "/login" ||
    pathname.startsWith("/api/dashboard/session") ||
    pathname.startsWith("/_next") ||
    pathname === "/favicon.ico"
  ) {
    return NextResponse.next();
  }

  const dashboardKey = process.env.DASHBOARD_ACCESS_KEY?.trim() || "";
  if (!dashboardKey) {
    if (!isProductionEnv() && process.env.ALLOW_UNAUTHENTICATED_DASHBOARD === "true") {
      return NextResponse.next();
    }
    if (pathname.startsWith("/api/")) {
      return NextResponse.json({ detail: "Unauthorized" }, { status: 401 });
    }
    const loginUrl = new URL("/login", request.url);
    return NextResponse.redirect(loginUrl);
  }

  const sessionCookie = request.cookies.get(SESSION_COOKIE_NAME)?.value || "";
  const valid = await verifySessionTokenEdge(sessionCookie, dashboardKey);
  if (!valid) {
    if (pathname.startsWith("/api/")) {
      return NextResponse.json({ detail: "Unauthorized" }, { status: 401 });
    }
    const loginUrl = new URL("/login", request.url);
    return NextResponse.redirect(loginUrl);
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
