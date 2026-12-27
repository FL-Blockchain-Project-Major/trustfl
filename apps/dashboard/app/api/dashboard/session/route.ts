import { NextRequest, NextResponse } from "next/server";
import {
  SESSION_COOKIE_NAME,
  isProductionEnv,
  safeTokenEqual,
  signSessionToken,
} from "../../../../libs/auth";
import { OIDC_SESSION_COOKIE_NAME, revokeOidcSession } from "../../../../libs/oidc";

const MAX_ATTEMPTS = 5;
const WINDOW_MS = 60 * 1000;
const LOCKOUT_MS = 5 * 60 * 1000;

interface AttemptRecord {
  failures: number;
  windowStart: number;
  lockedUntil: number;
}

const attemptsByClient = new Map<string, AttemptRecord>();

function _resetSessionRateLimiterForTests(): void {
  attemptsByClient.clear();
}

function getClientKey(request: NextRequest): string {
  const forwarded = request.headers.get("x-forwarded-for");
  if (forwarded) {
    const first = forwarded.split(",")[0]?.trim();
    if (first) return first;
  }
  return request.headers.get("x-real-ip")?.trim() || "unknown";
}

export async function POST(request: NextRequest) {
  const dashboardKey = process.env.DASHBOARD_ACCESS_KEY?.trim() || "";
  if (!dashboardKey) {
    return NextResponse.json(
      { detail: "Dashboard authentication is not configured" },
      { status: 503 },
    );
  }

  const clientKey = getClientKey(request);
  const now = Date.now();
  const record = attemptsByClient.get(clientKey);
  if (record && record.lockedUntil > now) {
    const retryAfter = Math.ceil((record.lockedUntil - now) / 1000);
    return NextResponse.json(
      { detail: "Too many failed login attempts. Try again later." },
      { status: 429, headers: { "Retry-After": String(retryAfter) } },
    );
  }

  let body: { key?: unknown } = {};
  try {
    body = (await request.json()) as { key?: unknown };
  } catch {
    return NextResponse.json({ detail: "Invalid JSON body" }, { status: 400 });
  }

  const providedKey = typeof body.key === "string" ? body.key.trim() : "";
  if (!providedKey || !safeTokenEqual(providedKey, dashboardKey)) {
    const current: AttemptRecord =
      record && now - record.windowStart < WINDOW_MS
        ? record
        : { failures: 0, windowStart: now, lockedUntil: 0 };
    current.failures += 1;
    if (current.failures >= MAX_ATTEMPTS) {
      current.lockedUntil = now + LOCKOUT_MS;
    }
    attemptsByClient.set(clientKey, current);
    return NextResponse.json({ detail: "Invalid dashboard access key" }, { status: 401 });
  }

  attemptsByClient.delete(clientKey);

  const token = signSessionToken(dashboardKey);
  const response = NextResponse.json({ authenticated: true }, { status: 200 });
  response.cookies.set({
    name: SESSION_COOKIE_NAME,
    value: token,
    httpOnly: true,
    sameSite: "strict",
    secure: isProductionEnv() && request.nextUrl.protocol === "https:",
    path: "/",
    maxAge: 8 * 60 * 60,
  });
  return response;
}

export async function DELETE(request?: NextRequest) {
  const oidcCookie = request?.cookies.get(OIDC_SESSION_COOKIE_NAME)?.value || "";
  if (oidcCookie) {
    await revokeOidcSession(oidcCookie);
  }
  const response = NextResponse.json({ authenticated: false }, { status: 200 });
  response.cookies.set({
    name: OIDC_SESSION_COOKIE_NAME,
    value: "",
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 0,
  });
  response.cookies.set({
    name: SESSION_COOKIE_NAME,
    value: "",
    httpOnly: true,
    sameSite: "strict",
    path: "/",
    maxAge: 0,
  });
  return response;
}
