"use client";

import { usePathname } from "next/navigation";
import { useState } from "react";
import { navigate } from "../libs/navigate";

/**
 * Thin bar shown on every signed-in page with a "Sign out" button.
 *
 * Sign-out calls DELETE /api/dashboard/session, which clears the dashboard session
 * cookie and, for Google sign-in, also revokes the session at the API.  A full page
 * navigation to /login follows, so no signed-in state is left in memory.
 */
export function SessionBar() {
  const pathname = usePathname();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (pathname === "/login") {
    return null;
  }

  const signOut = async () => {
    setBusy(true);
    setError("");
    try {
      const res = await fetch("/api/dashboard/session", { method: "DELETE" });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      navigate("/login");
    } catch {
      setError("Sign out failed. Please try again.");
      setBusy(false);
    }
  };

  return (
    <nav aria-label="Session" className="border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-[1440px] items-center justify-between px-4 py-2 text-sm">
        <span className="font-semibold tracking-tight text-slate-800">TrustFL</span>
        <div className="flex items-center gap-3">
          {error && (
            <span role="alert" className="text-red-600">
              {error}
            </span>
          )}
          <button
            type="button"
            onClick={() => void signOut()}
            disabled={busy}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
          >
            {busy ? "Signing out…" : "Sign out"}
          </button>
        </div>
      </div>
    </nav>
  );
}
