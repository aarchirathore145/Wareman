import { type Browser } from '@playwright/test';

import { API_BASE_URL, storageStatePath } from './env';
import { expect } from './fixtures';

export async function enableSouthPlacement(browser: Browser) {
  const context = await browser.newContext({ storageState: storageStatePath('admin') });
  try {
    const page = await context.newPage();
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Warehouse map' })).toBeVisible();
    const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
    const response = await page.request.patch(`${API_BASE_URL}/api/v1/warehouse/zones/DEMO_SOUTH/`, {
      headers: { Authorization: `Bearer ${access}` },
      data: { occupied_slot_cap: 2 },
    });
    expect(response.status()).toBe(204);
  } finally {
    await context.close();
  }
}
