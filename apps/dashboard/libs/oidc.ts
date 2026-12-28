/**
 * Google sign-in support for the dashboard.
 *
 * The API owns the OIDC flow (code exchange, ID-token signature check, role mapping,
 * session cookie, revocation).  The dashboard never validates that cookie itself: it
 * asks the API, server-to-server, so there is a single place that decides who is signed in.
 *
 * This module uses only `fetch` and `URL`, so it is safe to import from the Edge middleware.
 */

export const OIDC_SESSION_COOKIE_NAME = "trustfl_oidc_session";

const COOKIE_VALUE_PATTERN = /^[A-Za-z0-9._~+/=-]+$/;
const API_TIMEOUT_MS = 3000;

export type OidcSession = { email: string; role: string };

export type OidcSessionCheckResult =
  | { status: "ok"; session: OidcSession }
  | { status: "unauthorized" }
  | { status: "rate_limited" }
  | { status: "unavailable" };

function apiBase(): string {
  return process.env.INTERNAL_API_URL || process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
}

/** Browser-reachable API login URL, or null when Google sign-in is not configured. */
export function oidcLoginUrl(): string | null {
  const raw = process.env.OIDC_LOGIN_URL?.trim() || "";
  if (!raw) {
    return null;
  }
  try {
    const url = new URL(raw);
    return url.protocol === "http:" || url.protocol === "https:" ? url.toString() : null;
  } catch {
    return null;
  }
}

/** Ask the API whether this OIDC session cookie is valid, distinguishing rate limiting (429). */
export async function checkOidcSession(cookieValue: string): Promise<OidcSessionCheckResult> {
  if (!cookieValue || !COOKIE_VALUE_PATTERN.test(cookieValue)) {
    return { status: "unauthorized" };
  }
  try {
    const response = await fetch(`${apiBase()}/auth/oidc/session`, {
      cache: "no-store",
      headers: {
        Accept: "application/json",
        Cookie: `${OIDC_SESSION_COOKIE_NAME}=${cookieValue}`,
      },
      signal: AbortSignal.timeout(API_TIMEOUT_MS),
    });
    if (response.status === 429) {
      return { status: "rate_limited" };
    }
    if (!response.ok) {
      return { status: "unauthorized" };
    }
    const body = (await response.json()) as Partial<OidcSession>;
    if (typeof body.email !== "string" || typeof body.role !== "string") {
      return { status: "unauthorized" };
    }
    return { status: "ok", session: { email: body.email, role: body.role } };
  } catch {
    return { status: "unavailable" };
  }
}

/** Ask the API whether this OIDC session cookie is valid.  Any failure means "not signed in". */
export async function verifyOidcSession(cookieValue: string): Promise<OidcSession | null> {
  const result = await checkOidcSession(cookieValue);
  return result.status === "ok" ? result.session : null;
}

/** Best-effort server-side revocation so a stolen cookie stops working after sign-out. */
export async function revokeOidcSession(cookieValue: string): Promise<void> {
  if (!cookieValue || !COOKIE_VALUE_PATTERN.test(cookieValue)) {
    return;
  }
  try {
    await fetch(`${apiBase()}/auth/oidc/logout`, {
      method: "POST",
      cache: "no-store",
      headers: { Cookie: `${OIDC_SESSION_COOKIE_NAME}=${cookieValue}` },
      signal: AbortSignal.timeout(API_TIMEOUT_MS),
    });
  } catch {
    // The cookie is cleared in the browser either way; the API session also expires on its own.
  }
}
