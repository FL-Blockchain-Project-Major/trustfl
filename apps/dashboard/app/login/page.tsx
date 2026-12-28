"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { CircleAlert, ShieldAlert, ShieldCheck } from "lucide-react";

function GoogleLogo() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      aria-hidden="true"
      className="shrink-0"
    >
      <path
        fill="#4285F4"
        d="M23.49 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.47c-.29 1.48-1.14 2.73-2.4 3.58v3h3.86c2.26-2.09 3.56-5.17 3.56-8.82z"
      />
      <path
        fill="#34A853"
        d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.86-3c-1.08.72-2.45 1.16-4.07 1.16-3.13 0-5.78-2.11-6.73-4.96H1.29v3.09C3.26 21.3 7.31 24 12 24z"
      />
      <path
        fill="#FBBC05"
        d="M5.27 14.29c-.25-.72-.38-1.49-.38-2.29s.14-1.57.38-2.29V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.98-3.09z"
      />
      <path
        fill="#EA4335"
        d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.98 3.09c.95-2.85 3.6-4.96 6.73-4.96z"
      />
    </svg>
  );
}

export default function LoginPage() {
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [authErrorCode, setAuthErrorCode] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const router = useRouter();
  // NEXT_PUBLIC_* values are fixed at build time, so also ask the server at runtime.
  const [oidcEnabled, setOidcEnabled] = useState(process.env.NEXT_PUBLIC_OIDC_ENABLED === "true");

  useEffect(() => {
    const param = new URLSearchParams(window.location.search).get("error");
    if (param === "unauthorized" || param === "email_unverified") {
      setAuthErrorCode(param);
    } else if (param === "session_expired") {
      setError("Your session expired. Please sign in again.");
    }
    let cancelled = false;
    fetch("/api/auth/oidc/status", { cache: "no-store" })
      .then((res) => (res.ok ? res.json() : { enabled: false }))
      .then((data) => {
        if (!cancelled && data?.enabled === true) {
          setOidcEnabled(true);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  function clearAuthError() {
    setAuthErrorCode(null);
    window.history.replaceState(null, "", "/login");
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await fetch("/api/dashboard/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ key }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        setError(data.detail || "Authentication failed");
        return;
      }
      router.push("/rounds");
      router.refresh();
    } catch {
      setError("Network error while signing in");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex min-h-screen w-full flex-col items-center justify-center bg-[#f4f7fb] px-4 py-10">
      <div className="mb-6 flex items-center gap-2.5">
        <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#2675d8] text-white shadow-sm">
          <ShieldCheck size={20} strokeWidth={2.2} aria-hidden="true" />
        </span>
        <div>
          <p className="text-base font-bold leading-none tracking-tight text-[#10233f]">
            TrustFL
          </p>
          <p className="mt-0.5 text-xs text-[#64748b]">
            Federated Learning Platform
          </p>
        </div>
      </div>

      {authErrorCode ? (
        <section
          role="alert"
          className="w-full max-w-[420px] space-y-5 rounded-2xl border border-[#fed7d7] bg-white p-8 text-center shadow-[0_12px_32px_rgba(16,35,63,0.06)]"
        >
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-[#fff5f5] text-[#b91c1c]">
            <ShieldAlert size={24} strokeWidth={2} aria-hidden="true" />
          </div>
          <div className="space-y-2">
            <h1 className="text-[22px] font-bold tracking-tight text-[#10233f]">
              {authErrorCode === "email_unverified" ? "Email not verified" : "Access denied"}
            </h1>
            <p className="text-sm leading-relaxed text-[#64748b]">
              {authErrorCode === "email_unverified"
                ? "Your Google account email address is not verified. Verify your email with Google and try again."
                : "This email is not authorized to access this dashboard. Please sign in with an authorized account or contact your administrator."}
            </p>
          </div>
          <div className="space-y-2.5 pt-1">
            <button
              type="button"
              onClick={clearAuthError}
              className="w-full cursor-pointer rounded-lg bg-[#2675d8] px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-[#1d64bd] focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-[#bfdbfe]"
            >
              Back to sign in
            </button>
            {oidcEnabled && (
              <a
                href="/api/auth/oidc/login"
                className="flex w-full items-center justify-center gap-2.5 rounded-lg border border-[#dce5ef] bg-white px-4 py-2.5 text-sm font-semibold text-[#29415e] shadow-[0_1px_2px_rgba(16,35,63,0.04)] transition-colors hover:border-[#cbd5e1] hover:bg-[#f8fafc] focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-[#eaf2ff]"
              >
                <GoogleLogo />
                <span>Try another Google account</span>
              </a>
            )}
          </div>
        </section>
      ) : (
        <form
          onSubmit={handleSubmit}
          className="w-full max-w-[400px] space-y-5 rounded-2xl border border-[#e1eaf3] bg-white p-8 shadow-[0_12px_32px_rgba(16,35,63,0.06)]"
        >
        <div className="space-y-1.5">
          <h1 className="text-[22px] font-bold tracking-tight text-[#10233f]">
            Sign in
          </h1>
          <p className="text-sm leading-relaxed text-[#64748b]">
            Enter your dashboard access key to continue.
          </p>
        </div>

        {error && (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-lg border border-[#fed7d7] bg-[#fff5f5] px-3.5 py-2.5 text-sm text-[#9b2c2c]"
          >
            <CircleAlert size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>{error}</span>
          </div>
        )}

        <div className="space-y-1.5">
          <label
            htmlFor="dashboard-key"
            className="block text-xs font-semibold uppercase tracking-wider text-[#52647a]"
          >
            Access key
          </label>
          <input
            id="dashboard-key"
            type="password"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="Dashboard access key"
            autoComplete="current-password"
            required
            className="w-full rounded-lg border border-[#dce5ef] bg-white px-3.5 py-2.5 text-sm text-[#10233f] placeholder:text-[#94a3b8] transition-colors focus:border-[#2675d8] focus:outline-none focus:ring-3 focus:ring-[#eaf2ff]"
          />
        </div>

        <button
          type="submit"
          disabled={loading}
          className="w-full cursor-pointer rounded-lg bg-[#2675d8] px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-[#1d64bd] focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-[#bfdbfe] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {loading ? "Signing in..." : "Sign in"}
        </button>

        {oidcEnabled && (
          <>
            <div className="flex items-center gap-3">
              <span className="h-px flex-1 bg-[#e1eaf3]" />
              <span className="text-[11px] font-semibold uppercase tracking-wider text-[#94a3b8]">
                or
              </span>
              <span className="h-px flex-1 bg-[#e1eaf3]" />
            </div>
            <a
              href="/api/auth/oidc/login"
              className="flex w-full items-center justify-center gap-2.5 rounded-lg border border-[#dce5ef] bg-white px-4 py-2.5 text-sm font-semibold text-[#29415e] shadow-[0_1px_2px_rgba(16,35,63,0.04)] transition-colors hover:border-[#cbd5e1] hover:bg-[#f8fafc] focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-[#eaf2ff]"
            >
              <GoogleLogo />
              <span>Sign in with Google</span>
            </a>
          </>
        )}
        </form>
      )}

      <p className="mt-6 text-xs text-[#94a3b8]">
        Protected with HttpOnly dashboard sessions
      </p>
    </div>
  );
}
