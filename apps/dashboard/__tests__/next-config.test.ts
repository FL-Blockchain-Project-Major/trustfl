import nextConfig from "../next.config";

describe("Dashboard next.config.js security headers (O8)", () => {
  it("configures HSTS, X-Frame-Options, and nosniff (CSP is per-request, set in middleware)", async () => {
    const rules = await nextConfig.headers();
    expect(rules).toHaveLength(1);
    const headerKeys = rules[0].headers.map((h: { key: string }) => h.key);
    expect(headerKeys).toContain("Strict-Transport-Security");
    // A static CSP here would be intersected with the nonce CSP from middleware and block Next.js scripts.
    expect(headerKeys).not.toContain("Content-Security-Policy");
    expect(headerKeys).toContain("X-Frame-Options");
    expect(headerKeys).toContain("X-Content-Type-Options");
    expect(headerKeys).toContain("Permissions-Policy");
  });
});
