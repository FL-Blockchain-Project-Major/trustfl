import type { Metadata } from "next";
import "./globals.css";

// CSP uses a per-request nonce (see middleware.ts), so pages must render per request.
export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "TrustFL",
  description: "Federated Learning Platform",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-50">
        <main className="container mx-auto p-4">{children}</main>
      </body>
    </html>
  );
}
