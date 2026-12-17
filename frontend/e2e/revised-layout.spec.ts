import { devices } from '@playwright/test';

import { API_BASE_URL, storageStatePath } from './support/env';
import { expect, test } from './support/fixtures';

test.describe('Technician warehouse map', () => {
  test.use({ storageState: storageStatePath('technician') });

  test('renders the revised map and opens a location with the keyboard', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByRole('group', { name: 'Warehouse floor map' }).getByRole('button')).toHaveCount(25);
    await expect(page.getByTestId('cell-A1')).toHaveAttribute('data-state', 'transfer');
    await expect(page.getByTestId('cell-B1')).toHaveAttribute('data-state', 'occupied');
    await expect(page.getByTestId('cell-C1')).toHaveAttribute('data-state', 'free');
    await expect(page.getByTestId('cell-D1')).toHaveAttribute('data-state', 'blocked');
    await expect(page.getByTestId('revised-capacity')).toContainText('1 occupied');
    await expect(page.getByTestId('revised-capacity')).toContainText('1 blocked');
    await expect(page.getByRole('button', { name: 'Load pallet', exact: true })).toHaveCount(0);
    await page.getByTestId('cell-B1').focus();
    await page.keyboard.press('Enter');
    await expect(page.getByText('Pallet M3-STORED', { exact: true })).toBeVisible();
    await expect(page.getByText('Zone DEMO_NORTH', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Edit zone rules' })).toHaveCount(0);
  });

  test('finds an eligible rack within 15 seconds and explains an empty result', async ({ page }, testInfo) => {
    const started = Date.now();
    await page.goto('/');
    const selector = page.getByRole('textbox', { name: 'Pallet for eligibility' });
    await expect(selector).toBeVisible();
    await selector.click();
    await page.getByRole('option', { name: /^M3-ELIGIBLE/ }).click();
    await expect(page.getByRole('button', { name: 'C1', exact: true })).toBeVisible({ timeout: 15_000 });
    await page.getByRole('button', { name: 'C1', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Location C1' })).toBeVisible();
    const elapsed = Date.now() - started;
    testInfo.annotations.push({ type: 'eligibility-time-ms', description: String(elapsed) });
    expect(elapsed).toBeLessThan(15_000);
    await expect(page.getByText(/does not reserve a rack/)).toBeVisible();
    await expect(page.getByTestId('cell-A1')).not.toHaveAttribute('data-eligible', 'true');
    await expect(page.getByTestId('cell-D1')).not.toHaveAttribute('data-eligible', 'true');
    await expect(page.getByTestId('cell-A3')).not.toHaveAttribute('data-eligible', 'true');
    await selector.click();
    await page.getByRole('option', { name: /^M3-NO-MATCH/ }).click();
    await expect(page.getByText('No eligible racks for this pallet.')).toBeVisible();
    await expect(page.locator('[data-eligible=true]')).toHaveCount(0);
  });

  test('keeps the floor plan visible when a selected pallet is no longer eligible', async ({ page }) => {
    await page.route('**/api/v1/warehouse/map/?pallet=M3-ELIGIBLE', (route) =>
      route.fulfill({ status: 404, json: { error: {
        code: 'placement_pallet_unavailable', message: 'Select an inbound-staged pallet.',
      } } }),
    );
    await page.goto('/');
    await expect(page.getByTestId('cell-C1')).toBeVisible();
    await page.getByRole('textbox', { name: 'Pallet for eligibility' }).click();
    await page.getByRole('option', { name: /^M3-ELIGIBLE/ }).click();
    await expect(page.getByText('Could not check eligible racks')).toBeVisible();
    await expect(page.getByTestId('cell-C1')).toBeVisible();
    await expect(page.locator('[data-eligible=true]')).toHaveCount(0);
  });
});

test.describe('Administrator layout controls', () => {
  test.use({ storageState: storageStatePath('admin') });

  test('blocks an empty rack and reopens it with capacity refreshed', async ({ page }) => {
    await page.goto('/');
    const rack = page.getByTestId('cell-E1');
    await rack.click();
    const block = page.getByRole('button', { name: 'Block rack' });
    await expect(block).toBeDisabled();
    await page.getByLabel('Maintenance reason').fill('Inspect rack support');
    await block.click();
    await expect(rack).toHaveAttribute('data-state', 'blocked');
    await expect(page.getByText('Maintenance reason: Inspect rack support')).toBeVisible();
    await expect(page.getByTestId('revised-capacity')).toContainText('2 blocked');
    await page.getByRole('button', { name: 'Reopen rack' }).click();
    await expect(rack).toHaveAttribute('data-state', 'free');
    await expect(page.getByTestId('revised-capacity')).toContainText('1 blocked');
  });

  test('preserves occupied placements when editing a zone', async ({ page }) => {
    await page.goto('/');
    await page.getByTestId('cell-B1').click();
    const edit = page.getByRole('button', { name: 'Edit zone rules' });
    await edit.click();
    const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
    const concurrent = await page.request.patch(`${API_BASE_URL}/api/v1/warehouse/zones/DEMO_NORTH/`, {
      headers: { Authorization: `Bearer ${access}` },
      data: { allowed_categories: ['DEMO_GENERAL', 'DEMO_EXTRA'] },
    });
    expect(concurrent.status()).toBe(204);
    await page.getByLabel('Occupied-slot cap').fill('0');
    const save = page.getByRole('button', { name: 'Save zone rules' });
    await save.click();
    await expect(page.getByRole('alert')).toContainText('lower than the number of occupied racks');
    await page.getByLabel('Occupied-slot cap').fill('1');
    await save.click();
    await expect(page.getByText('1 occupied of 1 allowed slots (9 racks)')).toBeVisible();
    await expect(page.getByText(/Allowed categories: .*DEMO_EXTRA/)).toBeVisible();
    await expect(page.getByTestId('cell-B1')).toHaveAttribute('data-state', 'occupied');
  });
});

test('Auditor can inspect maintenance on mobile with no write or filter access', async ({ browser }) => {
  const context = await browser.newContext({ ...devices['Pixel 7'], storageState: storageStatePath('auditor') });
  try {
    const page = await context.newPage();
    await page.goto('/');
    await page.getByTestId('cell-D1').tap();
    const drawer = page.getByRole('dialog', { name: 'Location D1' });
    await expect(drawer.getByText('Maintenance reason: Demo inspection')).toBeVisible();
    await expect(drawer.getByRole('button', { name: 'Reopen rack' })).toHaveCount(0);
    await expect(page.getByLabel('Pallet for eligibility')).toHaveCount(0);
    const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
    const response = await page.request.post(`${API_BASE_URL}/api/v1/warehouse/location/D1/reopen/`, {
      headers: { Authorization: `Bearer ${access}` },
    });
    expect(response.status()).toBe(403);
    await page.keyboard.press('Escape');
    await expect(drawer).toBeHidden();
    await expect(page.getByTestId('cell-D1')).toHaveAttribute('data-state', 'blocked');
  } finally {
    await context.close();
  }
});
