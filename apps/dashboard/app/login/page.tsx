"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

export default function LoginPage() {
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const router = useRouter();
  // NEXT_PUBLIC_* values are fixed at build time, so also ask the server at runtime.
  const [oidcEnabled, setOidcEnabled] = useState(process.env.NEXT_PUBLIC_OIDC_ENABLED === "true");

  useEffect(() => {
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
    <main className="min-h-screen flex items-center justify-center bg-slate-950 text-slate-100 p-6">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-sm rounded-xl border border-slate-800 bg-slate-900 p-6 space-y-4 shadow-lg"
      >
        <h1 className="text-xl font-semibold">TrustFL Dashboard Sign In</h1>
        <p className="text-sm text-slate-400">
          Enter your dashboard access key to continue.
        </p>
        {error && (
          <div className="rounded-md bg-red-950/60 border border-red-800 px-3 py-2 text-sm text-red-200">
            {error}
          </div>
        )}
        <input
          type="password"
          value={key}
          onChange={(e) => setKey(e.target.value)}
          placeholder="Dashboard access key"
          required
          className="w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-emerald-500"
        />
        <button
          type="submit"
          disabled={loading}
          className="w-full rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-4 py-2 text-sm font-medium text-white"
        >
          {loading ? "Signing in..." : "Sign in"}
        </button>
        {oidcEnabled && (
          <a
            href="/api/auth/oidc/login"
            className="block w-full text-center rounded-md border border-slate-700 bg-slate-800 hover:bg-slate-700 px-4 py-2 text-sm font-medium text-slate-100"
          >
            Sign in with Google
          </a>
        )}
      </form>
    </main>
  );
}
