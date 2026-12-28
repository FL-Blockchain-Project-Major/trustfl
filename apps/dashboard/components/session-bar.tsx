"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { LogOut, ShieldCheck } from "lucide-react";
import { navigate } from "../libs/navigate";

const navItems = [
  { href: "/", label: "Overview" },
  { href: "/rounds", label: "Rounds" },
  { href: "/security", label: "Security" },
];

/**
 * Top navigation and session bar shown on every signed-in page with a "Sign out" button.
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

  const isActive = (href: string) =>
    href === "/" ? pathname === "/" : pathname?.startsWith(href) ?? false;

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
    <header className="sticky top-0 z-30 border-b border-[#e1eaf3] bg-white/95 backdrop-blur-sm">
      <nav
        aria-label="Session"
        className="mx-auto flex h-14 max-w-[1440px] items-center justify-between gap-4 px-4 sm:px-6"
      >
        <div className="flex min-w-0 items-center gap-6">
          <Link
            href="/"
            className="flex shrink-0 items-center gap-2 text-[#10233f] no-underline"
          >
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#2675d8] text-white shadow-sm">
              <ShieldCheck size={17} strokeWidth={2.2} aria-hidden="true" />
            </span>
            <span className="text-[15px] font-bold tracking-tight">TrustFL</span>
          </Link>

          <div className="hidden items-center gap-1 md:flex">
            {navItems.map((item) => {
              const active = isActive(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={
                    active
                      ? "rounded-lg bg-[#eaf2ff] px-3 py-1.5 text-[13px] font-semibold text-[#1d64bd] transition-colors"
                      : "rounded-lg px-3 py-1.5 text-[13px] font-medium text-[#52647a] transition-colors hover:bg-[#f1f5f9] hover:text-[#10233f]"
                  }
                >
                  {item.label}
                </Link>
              );
            })}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-3">
          {error && (
            <span role="alert" className="text-xs font-medium text-[#b91c1c]">
              {error}
            </span>
          )}
          <button
            type="button"
            onClick={() => void signOut()}
            disabled={busy}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-[#dce5ef] bg-white px-3 py-1.5 text-[13px] font-semibold text-[#29415e] transition-colors hover:border-[#cbd5e1] hover:bg-[#f8fafc] hover:text-[#10233f] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2675d8]/30 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <LogOut size={14} strokeWidth={2} aria-hidden="true" />
            <span>{busy ? "Signing out…" : "Sign out"}</span>
          </button>
        </div>
      </nav>

      <div className="flex items-center gap-1 overflow-x-auto border-t border-[#edf2f7] px-4 py-1.5 md:hidden">
        {navItems.map((item) => {
          const active = isActive(item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              aria-current={active ? "page" : undefined}
              className={
                active
                  ? "shrink-0 rounded-md bg-[#eaf2ff] px-2.5 py-1 text-xs font-semibold text-[#1d64bd]"
                  : "shrink-0 rounded-md px-2.5 py-1 text-xs font-medium text-[#52647a] hover:bg-[#f1f5f9] hover:text-[#10233f]"
              }
            >
              {item.label}
            </Link>
          );
        })}
      </div>
    </header>
  );
}
