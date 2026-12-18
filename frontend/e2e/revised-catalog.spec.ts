import { devices } from '@playwright/test';

import { API_BASE_URL, storageStatePath } from './support/env';
import { expect, test } from './support/fixtures';

test.describe('Administrator catalog', () => {
  test.use({ storageState: storageStatePath('admin') });

  test('creates a product, renames it and deactivates it without changing its identity', async ({ page }) => {
    await page.goto('/catalog');
    await page.getByRole('button', { name: 'New product' }).click();
    const form = page.getByRole('dialog', { name: 'Create product' });
    await form.getByRole('textbox', { name: /^SKU/ }).fill('M4-BROWSER-CREATE');
    await form.getByLabel('Product name').fill('New component');
    await form.getByLabel('Category code').fill('DEMO_GENERAL');
    await form.getByLabel('Tracks expiry').check();
    await form.getByRole('button', { name: 'Create product' }).click();
    const record = page.getByRole('row').filter({ hasText: 'M4-BROWSER-CREATE' });
    await expect(record).toContainText('New component');
    await record.getByRole('button', { name: 'Edit M4-BROWSER-CREATE' }).click();
    const edit = page.getByRole('dialog', { name: 'Edit M4-BROWSER-CREATE' });
    await expect(edit.getByRole('textbox', { name: /^SKU/ })).not.toBeEditable();
    await expect(edit.getByLabel('Category code')).not.toBeEditable();
    await edit.getByLabel('Product name').fill('Renamed component');
    await edit.getByLabel('Active for new receipts').uncheck();
    await edit.getByRole('button', { name: 'Save product' }).click();
    await expect(record).toContainText('Renamed component');
    await expect(record).toContainText('Inactive');
  });

  test('edits only descriptive pallet metadata', async ({ page }) => {
    await page.goto('/stock');
    await page.getByLabel('SKU, lot or pallet code').fill('M4-STAGED');
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    await page.getByRole('button', { name: 'M4-STAGED' }).click();
    const panel = page.getByRole('dialog', { name: 'Pallet M4-STAGED' });
    await expect(panel.getByText('Outbound staging')).toBeVisible();
    await panel.getByRole('button', { name: 'Edit metadata' }).click();
    await panel.getByLabel('Display description').fill('Handle as a single batch');
    await panel.getByLabel('Handling notes').fill('Keep dry');
    await panel.getByRole('button', { name: 'Save metadata' }).click();
    await expect(panel.getByText('Keep dry')).toBeVisible();
    await expect(panel.getByRole('row').filter({ hasText: 'M4-FIXTURE-LOT' })).toContainText('6');
    await expect(panel.getByText('Shipment M4-TEST-SHIPMENT')).toBeVisible();
  });
});

test('Auditor can inspect historical contents on mobile but cannot modify the catalog', async ({ browser }) => {
  const context = await browser.newContext({ ...devices['Pixel 7'], storageState: storageStatePath('auditor') });
  try {
    const page = await context.newPage();
    await page.goto('/catalog');
    await expect(page.getByRole('row').filter({ hasText: 'M4-FIXTURE-SKU' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'New product' })).toHaveCount(0);
    await page.goto('/stock');
    await page.getByLabel('SKU, lot or pallet code').fill('M4-FIXTURE-LOT');
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    const historicalRow = page.getByRole('row').filter({ hasText: 'M4-HISTORY' });
    await expect(historicalRow.getByRole('cell', { name: '9007199254740993', exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'M4-HISTORY' }).tap();
    const panel = page.getByRole('dialog', { name: 'Pallet M4-HISTORY' });
    await expect(panel.getByText('Final dispatched contents', { exact: false })).toBeVisible();
    await expect(panel.getByRole('cell', { name: '9007199254740993', exact: true })).toBeVisible();
    await expect(panel.getByRole('row').filter({ hasText: 'M4-FIXTURE-LOT' }).getByRole('cell').last()).toHaveText('0');
    await expect(panel.getByRole('button', { name: 'Edit metadata' })).toHaveCount(0);
    const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
    const denied = await page.request.patch(`${API_BASE_URL}/api/v1/catalog/stock/pallet/?code=M4-HISTORY`, {
      headers: { Authorization: `Bearer ${access}` },
      data: { handling_notes: 'Should be denied' },
    });
    expect(denied.status()).toBe(403);
  } finally {
    await context.close();
  }
});
