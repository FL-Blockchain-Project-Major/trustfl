import type { Metadata } from "next";
import "./globals.css";
import { SessionBar } from "../components/session-bar";
import { PageContainer } from "../components/page-container";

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
      <body className="min-h-screen bg-[#f4f7fb] text-[#10233f]">
        <a href="#main-content" className="skip-link">
          Skip to main content
        </a>
        <SessionBar />
        <PageContainer>{children}</PageContainer>
      </body>
    </html>
  );
}
