import nextConfig from "../next.config";

describe("Dashboard next.config.js security headers (O8)", () => {
  it("configures HSTS, CSP, X-Frame-Options, and nosniff", async () => {
    const rules = await nextConfig.headers();
    expect(rules).toHaveLength(1);
    const headerKeys = rules[0].headers.map((h: { key: string }) => h.key);
    expect(headerKeys).toContain("Strict-Transport-Security");
    expect(headerKeys).toContain("Content-Security-Policy");
    expect(headerKeys).toContain("X-Frame-Options");
    expect(headerKeys).toContain("X-Content-Type-Options");
    expect(headerKeys).toContain("Permissions-Policy");
  });
});
