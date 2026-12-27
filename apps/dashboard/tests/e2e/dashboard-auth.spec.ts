import { test, expect } from '@playwright/test';

const DASHBOARD_KEY = process.env.DASHBOARD_ACCESS_KEY || 'ci-dashboard';

test.describe('dashboard browser e2e', () => {
  test('login, CSP compliance, federation display, and blockchain tab', async ({ page }) => {
    const cspViolations: string[] = [];
    const consoleErrors: string[] = [];

    // Collect CSP violations across every page load. The binding survives navigations,
    // so violations on /login, /rounds and / are all recorded.
    await page.exposeFunction('__trustflReportCsp', (directive: string, blockedUri: string) => {
      cspViolations.push(`${directive} blocked ${blockedUri}`);
    });
    await page.addInitScript(() => {
      document.addEventListener('securitypolicyviolation', (event) => {
        (window as unknown as { __trustflReportCsp: (d: string, b: string) => void }).__trustflReportCsp(
          event.violatedDirective || '',
          event.blockedURI || '',
        );
      });
    });

    page.on('console', (msg) => {
      // The dashboard ships no favicon yet; a 404 for it is not an application error.
      if (msg.type() === 'error' && !msg.location().url.endsWith('/favicon.ico')) {
        consoleErrors.push(msg.text());
      }
    });
    page.on('pageerror', (error) => consoleErrors.push(`uncaught: ${error.message}`));

    // --- Step 1: the login page loads cleanly (no trailing slash) ---
    await page.goto('/login', { waitUntil: 'load' });
    await expect(page.locator('input[placeholder="Dashboard access key"]')).toBeVisible();
    expect(cspViolations, 'CSP violations on /login').toEqual([]);
    expect(consoleErrors, 'console errors on /login').toEqual([]);

    // --- Step 2: sign in; the app redirects to /rounds ---
    await page.fill('input[placeholder="Dashboard access key"]', DASHBOARD_KEY);
    await Promise.all([page.waitForURL('**/rounds'), page.click('button[type="submit"]')]);
    await expect(page.getByRole('heading', { name: 'Rounds', level: 2 })).toBeVisible();

    // --- Step 3: the operations console (/) shows the fed-default federation ---
    await page.goto('/');
    const federation = page.locator('#federation');
    await expect(federation).toBeVisible();
    await expect(federation).toHaveValue('fed-default');

    // --- Step 4: the Blockchain tab lists confirmed transactions ---
    // Use the tab button: a metric card elsewhere on the page also contains the word "Blockchain".
    await page.getByRole('button', { name: /^Blockchain/ }).click();
    await expect(page.getByRole('heading', { name: 'Blockchain', level: 2 })).toBeVisible();
    const rows = page.locator('table tbody tr');
    await expect(rows.first()).toBeVisible();
    expect(await rows.count()).toBeGreaterThan(0);
    await expect(page.locator('table')).toContainText('CONFIRMED');

    // --- No CSP violations or console errors anywhere along the way ---
    expect(cspViolations, 'CSP violations during login and navigation').toEqual([]);
    expect(consoleErrors, 'console errors during login and navigation').toEqual([]);
  });

  test('sign out ends the session', async ({ page }) => {
    await page.goto('/login', { waitUntil: 'load' });
    await page.fill('input[placeholder="Dashboard access key"]', DASHBOARD_KEY);
    await Promise.all([page.waitForURL('**/rounds'), page.click('button[type="submit"]')]);

    // The session bar offers "Sign out" on signed-in pages and not on /login.
    const signOut = page.getByRole('button', { name: 'Sign out' });
    await expect(signOut).toBeVisible();
    await Promise.all([page.waitForURL('**/login'), signOut.click()]);
    await expect(page.locator('input[placeholder="Dashboard access key"]')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Sign out' })).toHaveCount(0);

    // The session is really gone: protected pages and the data proxy refuse us.
    await page.goto('/rounds');
    await expect(page).toHaveURL(/\/login$/);
    const proxied = await page.request.get('/api/dashboard/federations');
    expect(proxied.status()).toBe(401);
  });
});
