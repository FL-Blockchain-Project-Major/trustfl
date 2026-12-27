import { NextResponse } from "next/server";
import { oidcLoginUrl } from "../../../../../libs/oidc";

export const dynamic = "force-dynamic";

/** Public: tells the login page at runtime whether to offer "Sign in with Google". */
export async function GET() {
  return NextResponse.json(
    { enabled: oidcLoginUrl() !== null },
    { status: 200, headers: { "Cache-Control": "no-store" } },
  );
}
