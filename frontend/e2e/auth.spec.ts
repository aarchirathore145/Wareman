import { API_BASE_URL, credentials } from './support/env';
import { expect, test } from './support/fixtures';
import { LoginPage } from './support/pages';

// These tests start signed out (no saved storage state).
test.describe('authentication', () => {
  test('rejects a wrong password with a clear message and no session', async ({ page }) => {
    const { email } = credentials('technician');
    await page.goto('/login');
    const login = new LoginPage(page);

    await login.signIn(email, 'definitely-not-the-password');

    await expect(login.error).toContainText('No active account');
    await expect(page).toHaveURL(/\/login$/);
    expect(await page.evaluate(() => localStorage.getItem('wms.session'))).toBeNull();
  });

  test('a deep link survives the login redirect', async ({ page }) => {
    const { email, password } = credentials('auditor');

    await page.goto('/dashboard');
    await expect(page).toHaveURL(/\/login$/);
    await new LoginPage(page).signIn(email, password);

    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByRole('heading', { name: 'Auditor dashboard' })).toBeVisible();
  });

  test('sign-in waits for a sleeping server instead of failing', async ({ page }) => {
    const { email, password } = credentials('technician');
    // Simulate a free-tier cold start: the health check fails for the first 6 seconds.
    const wakesAt = Date.now() + 6_000;
    await page.route('**/health/', (route) =>
      Date.now() < wakesAt ? route.fulfill({ status: 503, body: '' }) : route.continue(),
    );
    let loginSentAt = 0;
    page.on('request', (request) => {
      if (request.method() === 'POST' && request.url().endsWith('/api/v1/auth/login/')) {
        loginSentAt = Date.now();
      }
    });

    await page.goto('/login');
    const notice = page.getByTestId('server-waking');
    await expect(notice).toBeVisible({ timeout: 10_000 });
    await new LoginPage(page).signIn(email, password);

    await expect(page.getByRole('heading', { name: 'Warehouse map' })).toBeVisible({ timeout: 15_000 });
    expect(loginSentAt).toBeGreaterThanOrEqual(wakesAt);
    await expect(notice).toBeHidden();
  });

  test('signing out ends the session for protected pages', async ({ page }) => {
    const { email, password } = credentials('technician');
    await page.goto('/login');
    await new LoginPage(page).signIn(email, password);
    await expect(page.getByRole('heading', { name: 'Warehouse map' })).toBeVisible();

    const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);

    await page.getByTestId('account-menu').click();
    await page.getByRole('menuitem', { name: 'Sign out' }).click();

    await expect(page).toHaveURL(/\/login$/);
    const replay = await page.request.get(`${API_BASE_URL}/api/v1/auth/me/`, {
      headers: { Authorization: `Bearer ${access}` },
    });
    expect(replay.status()).toBe(401);
    await page.goto('/shuttle');
    await expect(page).toHaveURL(/\/login$/);
  });

  test('sign-out propagates to a shared tab and leaves an independent login active', async ({ page, browser }) => {
    const { email, password } = credentials('technician');
    await page.goto('/login');
    await new LoginPage(page).signIn(email, password);
    const map = { name: 'Warehouse map' };
    await expect(page.getByRole('heading', map)).toBeVisible();

    const sharedTab = await page.context().newPage();
    const independent = await browser.newContext({ storageState: { cookies: [], origins: [] } });
    try {
      const secondLogin = await independent.newPage();
      await Promise.all([sharedTab.goto('/'), secondLogin.goto('/login')]);
      await new LoginPage(secondLogin).signIn(email, password);
      await expect(sharedTab.getByRole('heading', map)).toBeVisible();
      await expect(secondLogin.getByRole('heading', map)).toBeVisible();

      await page.getByTestId('account-menu').click();
      await page.getByRole('menuitem', { name: 'Sign out' }).click();
      await expect(sharedTab).toHaveURL(/\/login$/);
      await secondLogin.reload();
      await expect(secondLogin.getByRole('heading', map)).toBeVisible();
    } finally {
      await independent.close();
    }
  });

  test('two tabs share one real refresh after both see an expired access response', async ({ page }) => {
    const { email, password } = credentials('technician');
    await page.goto('/login');
    await new LoginPage(page).signIn(email, password);
    await expect(page.getByRole('heading', { name: 'Warehouse map' })).toBeVisible();
    const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access);
    const origin = new URL(page.url()).origin;
    let staleRequests = 0;
    let rotations = 0;
    let bothExpired!: () => void;
    const twoExpiredResponses = new Promise<void>((resolve) => { bothExpired = resolve; });

    const context = page.context();
    await context.route('**/api/v1/auth/me/', (route) => {
      if (route.request().headers().authorization !== `Bearer ${access}`) return route.continue();
      if (++staleRequests === 2) bothExpired();
      return route.fulfill({ status: 401, headers: { 'Access-Control-Allow-Origin': origin } });
    });
    await context.route('**/api/v1/auth/refresh/', async (route) => {
      if (route.request().method() === 'POST') {
        rotations += 1;
        await twoExpiredResponses;
      }
      await route.continue();
    });

    const sharedTab = await context.newPage();
    await Promise.all([page.goto('/'), sharedTab.goto('/')]);
    await expect(page.getByRole('heading', { name: 'Warehouse map' })).toBeVisible();
    await expect(sharedTab.getByRole('heading', { name: 'Warehouse map' })).toBeVisible();
    expect(staleRequests).toBe(2);
    expect(rotations).toBe(1);
  });
});
