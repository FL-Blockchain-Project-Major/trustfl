import { NextResponse } from "next/server";
import { oidcLoginUrl } from "../../../../../libs/oidc";

// The target comes from runtime configuration, so this route must never be prerendered.
export const dynamic = "force-dynamic";

export async function GET() {
  const target = oidcLoginUrl();
  if (!target) {
    return NextResponse.json({ detail: "Google sign-in is not configured" }, { status: 404 });
  }
  return NextResponse.redirect(target, 302);
}
