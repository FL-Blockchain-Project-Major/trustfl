"use client";

import { usePathname } from "next/navigation";

export function PageContainer({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  if (pathname === "/login") {
    return (
      <main id="main-content" tabIndex={-1} className="min-h-screen w-full outline-none">
        {children}
      </main>
    );
  }

  return (
    <main
      id="main-content"
      tabIndex={-1}
      className="mx-auto w-full max-w-[1440px] px-4 pt-6 pb-16 outline-none sm:px-6"
    >
      {children}
    </main>
  );
}
