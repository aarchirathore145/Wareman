import { expect, test } from './support/fixtures';
import { API_BASE_URL, storageStatePath } from './support/env';
import { enableSouthPlacement } from './support/revised-stock';

test.use({ storageState: storageStatePath('technician') });

test('puts away, transfers, returns and dispatches a pallet through the operator UI', async ({ page, browser }) => {
  await enableSouthPlacement(browser);
  const code = 'M6-BROWSER-PALLET';
  const receipt = 'M6-BROWSER-RECEIPT';
  const shipment = 'M6-BROWSER-SHIPMENT';
  await page.goto('/');
  const picker = page.getByRole('textbox', { name: 'Pallet for eligibility' });
  await expect(picker).toBeVisible();
  const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
  async function seed(endpoint: string, body: object) {
    const response = await page.request.post(`${API_BASE_URL}/api/v1/dock/${endpoint}/`, {
      headers: { Authorization: `Bearer ${access}` },
      data: { request_key: crypto.randomUUID(), code, ...body },
    });
    expect(response.status()).toBe(200);
  }
  await seed('drafts', { receipt_reference: receipt, category_code: 'DEMO_GENERAL' });
  await seed('draft-lines', { expected_revision: '0', sku: 'M4-FIXTURE-SKU', lot_code: 'M6-LOT', units: '15' });
  await seed('receive', { expected_revision: '1', receipt_reference: receipt });
  await page.reload();
  await picker.click();
  await page.getByRole('option', { name: new RegExp(`^${code}`) }).click();
  await page.getByRole('button', { name: 'B4', exact: true }).click();
  await page.getByRole('button', { name: `Load ${code} into B4` }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Operation reference' })).toBeVisible();
  await expect(page.getByTestId('cell-B4')).toHaveAttribute('aria-label', /occupied/i);

  await page.getByRole('button', { name: 'Transfer pallet' }).click();
  await page.getByLabel('Destination rack').fill('B4');
  await page.getByRole('button', { name: 'Confirm transfer' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Rejection reference' })).toContainText('Choose a different destination rack');
  await page.getByLabel('Destination rack').fill('C4');
  await page.getByRole('button', { name: 'Confirm transfer' }).click();
  await expect(page.getByTestId('cell-C4')).toHaveAttribute('aria-label', /occupied/i);
  await page.getByTestId('cell-C4').click();
  await page.getByRole('button', { name: 'Unload for shipment' }).click();
  await page.getByLabel('Shipment reference').fill(shipment);
  await page.getByRole('button', { name: 'Confirm unload' }).click();
  await expect(page.getByTestId('cell-C4')).not.toHaveAttribute('aria-label', /occupied/i);

  await page.goto('/dock');
  await page.getByRole('tab', { name: 'Outbound' }).click();
  let outbound = page.getByRole('article', { name: code });
  await expect(outbound).toContainText(shipment);
  await outbound.getByRole('button', { name: 'Return to rack' }).click();
  await outbound.getByLabel('Destination rack').fill('B4');
  await outbound.getByLabel('Return reason').fill('Carrier rescheduled');
  await outbound.getByRole('button', { name: 'Confirm return' }).click();
  await expect(outbound).toHaveCount(0);

  await page.goto('/?location=B4');
  await page.getByRole('button', { name: 'Unload for shipment' }).click();
  await page.getByLabel('Shipment reference').fill(shipment);
  await page.getByRole('button', { name: 'Confirm unload' }).click();
  await expect(page.getByTestId('cell-B4')).not.toHaveAttribute('aria-label', /occupied/i);

  await page.goto('/dock');
  await page.getByRole('tab', { name: 'Outbound' }).click();
  outbound = page.getByRole('article', { name: code });
  await outbound.getByRole('button', { name: 'Dispatch pallet' }).click();
  await outbound.getByRole('button', { name: 'Confirm dispatch' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Operation reference' })).toBeVisible();
  await expect(outbound).toHaveCount(0);
  await page.goto('/stock');
  await page.getByLabel('SKU, lot or pallet code').fill(code);
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  const row = page.getByRole('row').filter({ hasText: code });
  await expect(row.getByRole('cell', { name: '15', exact: true })).toBeVisible();
  await expect(row.getByRole('cell').last()).toHaveText('0');
});
