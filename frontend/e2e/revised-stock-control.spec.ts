import { API_BASE_URL, storageStatePath } from './support/env';
import { expect, test } from './support/fixtures';

test.use({ storageState: storageStatePath('technician') });

test('records a count, requests a correction and lets another actor approve it', async ({ page, browser }) => {
  const code = 'M8-COUNT-PALLET';
  const sku = 'M4-FIXTURE-SKU';
  await page.goto('/stock-control');
  await expect(page.getByRole('heading', { name: 'Stock control' })).toBeVisible();
  const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
  const commands = [
    ['drafts', { receipt_reference: 'M8-IN', category_code: 'DEMO_GENERAL' }],
    ['draft-lines', { expected_revision: '0', sku, lot_code: 'M8-COUNT-LOT', units: '12' }],
    ['receive', { expected_revision: '1', receipt_reference: 'M8-IN' }],
  ] as const;
  for (const [endpoint, fields] of commands) {
    const reply = await page.request.post(`${API_BASE_URL}/api/v1/dock/${endpoint}/`, {
      headers: { Authorization: `Bearer ${access}` },
      data: { ...fields, code, request_key: crypto.randomUUID() },
    });
    expect(reply.status(), endpoint).toBe(200);
  }

  await page.getByLabel('Pallet code').fill(code);
  await page.getByRole('button', { name: 'Search pallet' }).click();
  await page.getByRole('button', { name: 'Open stock count' }).click();
  const count = page.getByRole('article', { name: /^Count / });
  await expect(count).toContainText(code);
  const countName = await count.getAttribute('aria-label');
  await count.getByRole('button', { name: 'Record observations' }).click();
  await count.getByLabel('Observed M4-FIXTURE-SKU / M8-COUNT-LOT').fill('9');
  await count.getByRole('button', { name: 'Submit count' }).click();
  await expect(count.getByRole('cell', { name: '-3', exact: true })).toBeVisible();
  await expect(count).toContainText('submitted');

  await page.getByRole('tab', { name: 'Adjustments' }).click();
  await page.getByRole('button', { name: 'New adjustment' }).click();
  await page.getByLabel('Find lots by SKU').fill(sku);
  await page.getByRole('button', { name: 'Find lots' }).click();
  await page.getByRole('button', { name: 'Add M8-COUNT-LOT' }).click();
  await page.getByLabel('Signed change for M4-FIXTURE-SKU / M8-COUNT-LOT').fill('-3');
  await page.getByLabel('Linked count ID (optional)').fill(countName!.replace('Count ', ''));
  await page.getByLabel('Adjustment reason').fill('Three units damaged');
  await page.getByRole('button', { name: 'Request adjustment' }).click();
  await expect(page.getByRole('article', { name: /^Adjustment / })).toContainText('pending');
  await expect(page.getByRole('button', { name: 'Approve adjustment' })).toHaveCount(0);

  const admin = await browser.newContext({ storageState: storageStatePath('admin') });
  try {
    const manager = await admin.newPage();
    await manager.goto('/stock-control');
    await manager.getByLabel('Pallet code').fill(code);
    await manager.getByRole('button', { name: 'Search pallet' }).click();
    await manager.getByRole('tab', { name: 'Adjustments' }).click();
    const pending = manager.getByRole('article', { name: /^Adjustment / });
    await pending.getByRole('button', { name: 'Approve adjustment' }).click();
    await expect(manager.getByRole('status').filter({ hasText: 'Operation reference' })).toBeVisible();
    await expect(pending).toContainText('approved');
    await manager.goto('/stock');
    await manager.getByLabel('SKU, lot or pallet code').fill(code);
    await manager.getByRole('button', { name: 'Search', exact: true }).click();
    await expect(manager.getByRole('row').filter({ hasText: code }).getByRole('cell').last()).toHaveText('9');
  } finally {
    await admin.close();
  }
});
