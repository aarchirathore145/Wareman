import { devices, type Page } from '@playwright/test';

import { API_BASE_URL, storageStatePath } from './support/env';
import { expect, test } from './support/fixtures';

async function registerDraft(page: Page, code: string) {
  await page.goto('/dock');
  await page.getByLabel('Pallet code').fill(code);
  await page.getByRole('textbox', { name: 'Inbound reference', exact: true }).fill('M5-PAPERWORK');
  await page.getByLabel('Category code').fill('DEMO_GENERAL');
  await page.getByRole('button', { name: 'Register draft' }).click();
  const draft = page.getByRole('article', { name: code, exact: true });
  await expect(draft).toBeVisible();
  return draft;
}

test.describe('Technician receiving', () => {
  test.use({ storageState: storageStatePath('technician') });

  test('receives a draft once across a lost response and updates adjacent inventory views', async ({ page }) => {
    const code = 'M5-BROWSER-RECEIVE';
    const draft = await registerDraft(page, code);
    await draft.getByRole('button', { name: 'Receive pallet' }).click();
    await draft.getByRole('button', { name: 'Confirm receipt' }).click();
    const rejection = page.getByRole('alert').filter({ hasText: 'Rejection reference' });
    await expect(rejection).toContainText('Add at least one item');
    await expect(rejection).toContainText(/Rejection reference: [0-9a-f-]{36}/);
    await draft.getByRole('textbox', { name: 'SKU', exact: true }).fill('M4-FIXTURE-SKU');
    await draft.getByLabel('Lot code').fill('M5-BROWSER-LOT');
    await draft.getByLabel('Quantity').fill('12');
    await draft.getByRole('button', { name: 'Add line' }).click();
    await expect(draft.getByRole('cell', { name: '12', exact: true })).toBeVisible();
    await draft.getByRole('button', { name: 'Edit lot M5-BROWSER-LOT' }).click();
    await draft.getByLabel('Quantity').fill('19');
    await draft.getByRole('button', { name: 'Save line' }).click();
    await expect(draft.getByRole('cell', { name: '19', exact: true })).toBeVisible();
    await draft.getByRole('button', { name: 'Confirm receipt' }).click();
    await expect(rejection).toContainText('The pallet changed.');
    await draft.getByRole('button', { name: 'Receive pallet' }).click();
    await draft.getByRole('button', { name: 'Receive pallet' }).click();

    const attempts: string[] = [];
    const references: string[] = [];
    await page.route('**/api/v1/dock/receive/', async (route) => {
      if (route.request().method() !== 'POST') return route.continue();
      attempts.push(route.request().postDataJSON().request_key as string);
      const response = await route.fetch();
      if (response.ok()) references.push((await response.json()).reference as string);
      if (attempts.length === 1) return route.abort();
      return route.fulfill({ response });
    });
    await draft.getByRole('button', { name: 'Confirm receipt' }).dblclick();
    await expect(page.getByRole('button', { name: 'Retry submission' })).toBeVisible();
    expect(attempts).toHaveLength(1);
    await page.getByRole('button', { name: 'Retry submission' }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Operation reference' })).toBeVisible();
    expect(attempts).toHaveLength(2);
    expect(attempts[0]).toBe(attempts[1]);
    expect(references).toHaveLength(2);
    expect(references[0]).toBe(references[1]);
    await expect(page.getByRole('status').filter({ hasText: 'Operation reference' })).toContainText(references[0]!);
    await expect(draft).toHaveCount(0);
    await page.getByRole('tab', { name: 'Inbound' }).click();
    await expect(page.getByRole('article', { name: code })).toContainText('Receipt M5-PAPERWORK');

    await page.goto('/stock');
    await page.getByLabel('SKU, lot or pallet code').fill(code);
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    await expect(page.getByRole('row').filter({ hasText: code }).getByRole('cell').last()).toHaveText('19');

    await page.goto('/');
    const selector = page.getByRole('textbox', { name: 'Pallet for eligibility' });
    await selector.click();
    await page.getByRole('option', { name: new RegExp(code) }).click();
    await expect(page.getByRole('status').filter({ hasText: /[1-9][0-9]* eligible racks?/i })).toBeVisible();
  });

  test('shows an invalid line rejection and voids the draft with a reason', async ({ page }) => {
    const draft = await registerDraft(page, 'M5-BROWSER-VOID');
    await draft.getByRole('textbox', { name: 'SKU', exact: true }).fill('M4-NOT-A-SKU');
    await draft.getByLabel('Lot code').fill('M5-BROWSER-VOID-LOT');
    await draft.getByLabel('Quantity').fill('3');
    await draft.getByRole('button', { name: 'Add line' }).click();
    await expect(page.getByRole('alert').filter({ hasText: 'Rejection reference' })).toContainText('The SKU was not found.');
    await draft.getByRole('button', { name: 'Void draft' }).click();
    await draft.getByLabel('Void reason').fill('Delivery cancelled');
    await draft.getByRole('button', { name: 'Confirm void' }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Operation reference' })).toBeVisible();
    await expect(draft).toHaveCount(0);
  });
});

test('Auditor inspects dock queues on mobile without access to stock commands', async ({ browser }) => {
  const context = await browser.newContext({ ...devices['Pixel 7'], storageState: storageStatePath('auditor') });
  try {
    const page = await context.newPage();
    await page.goto('/dock');
    await expect(page.getByRole('tab', { name: 'Inbound' })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('tab', { name: 'Drafts' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Register draft' })).toHaveCount(0);
    await page.getByRole('tab', { name: 'Outbound' }).tap();
    await expect(page.getByRole('article', { name: 'M4-STAGED' })).toContainText('Shipment M4-TEST-SHIPMENT');
    const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
    const denied = await page.request.post(`${API_BASE_URL}/api/v1/dock/drafts/`, {
      headers: { Authorization: `Bearer ${access}` },
      data: {},
    });
    expect(denied.status()).toBe(403);
  } finally {
    await context.close();
  }
});
