import { expect, test as setup } from '@playwright/test';

import { ROLES, ROLE_LABEL, credentials, storageStatePath } from './support/env';
import { LoginPage } from './support/pages';

/**
 * Signs in once per role through the real login form and saves the browser
 * state. Other tests start already authenticated, which keeps them fast and
 * avoids tripping the API's login rate limit.
 */
const dashboardTitle = process.env.E2E_WAREHOUSE_MODE === 'revised'
  ? 'Warehouse dashboard' : 'Auditor dashboard';

for (const role of ROLES) {
  setup(`sign in as ${role}`, async ({ page }) => {
    const { email, password } = credentials(role);
    await page.goto('/login');
    await new LoginPage(page).signIn(email, password);

    await expect(page.getByTestId('current-role')).toHaveText(ROLE_LABEL[role]);
    await expect(page.getByRole('heading', {
      name: role === 'auditor' ? dashboardTitle : 'Warehouse map',
    })).toBeVisible();
    await page.context().storageState({ path: storageStatePath(role) });
  });
}
