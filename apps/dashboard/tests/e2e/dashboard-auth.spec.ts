import { test, expect } from '@playwright/test';

const DASHBOARD_KEY = process.env.DASHBOARD_ACCESS_KEY || 'ci-dashboard';

test.describe('dashboard browser e2e', () => {
  test('login, CSP compliance, federation display, and blockchain tab', async ({ page }: { page: import('@playwright/test').Page }) => {
    // --- CSP violation capture ---
    let cspViolations: Array<{ directive: string; blockedUri: string }> = [];
    let consoleErrors: string[] = [];

    // Capture CSP violations injected into the page.
    await page.addInitScript(() => {
      (window as any).__trustfl_csp_violations = [];
      const handler = (e: SecurityPolicyViolationEvent) => {
        const violations = (window as any).__trustfl_csp_violations || [];
        violations.push({
          directive: e.violatedDirective || '',
          blockedUri: e.blockedURI || '',
        });
        (window as any).__trustfl_csp_violations = violations;
      };
      document.addEventListener('securitypolicyviolation', handler);
    });

    // Collect console.error messages.
    page.on('console', (msg) => {
      // The dashboard ships no favicon yet; a 404 for it is not an app error.
      if (msg.type() === 'error' && !msg.location().url.endsWith('/favicon.ico')) {
        consoleErrors.push(msg.text());
      }
    });

    // --- Step 1: Open /login (no trailing slash) ---
    await page.goto('/login', { waitUntil: 'load' });

    // Assert no CSP violations or console errors on page load.
    const loadViolations = await page.evaluate(() => (window as any).__trustfl_csp_violations || []);
    const loadErrors = consoleErrors.filter((t) => !t.includes('navigated') && !t.includes('redirect'));
    expect(loadViolations).toHaveLength(0);
    expect(loadErrors).toHaveLength(0);

    // --- Step 2: Log in with the dashboard key ---
    await page.fill('input[placeholder="Dashboard access key"]', DASHBOARD_KEY);
    await Promise.all([
      page.click('button[type="submit"]'),
      page.waitForSelector('#federation', { timeout: 15000 }),
    ]);

    // --- Step 3: Assert fed-default is shown in the federation ---
    const federationValue = await page.locator('#federation').inputValue();
    expect(federationValue).toContain('fed-default');

    // --- Step 4: Navigate to the Blockchain tab and assert transactions listed ---
    await page.click('text=Blockchain');
    await page.waitForSelector('table tbody tr', { timeout: 15000 });
    const txCount = await page.locator('table tbody tr').count();
    expect(txCount).toBeGreaterThan(0);

    // Assert no CSP violations or console errors occurred during login or navigation.
    const finalViolations = await page.evaluate(() => (window as any).__trustfl_csp_violations || []);
    const finalErrors = consoleErrors.filter((t) => !t.includes('navigated') && !t.includes('redirect'));
    expect(finalViolations).toHaveLength(0);
    expect(finalErrors).toHaveLength(0);
  });
});
