import { expect, test } from './support/fixtures';
import { API_BASE_URL, storageStatePath } from './support/env';
import { enableSouthPlacement } from './support/revised-stock';

test.use({ storageState: storageStatePath('technician') });

test('dispatch retry keeps the original result reference and refreshes the outbound queue', async ({ page, browser }) => {
  await enableSouthPlacement(browser);
  const code = 'M7-BROWSER-PALLET';
  const shipment = 'M7-BROWSER-SHIPMENT';
  await page.goto('/dock');
  await expect(page.getByRole('heading', { name: 'Dock queues' })).toBeVisible();
  const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
  const commands = [
    ['dock/drafts', { receipt_reference: 'M7-IN', category_code: 'DEMO_GENERAL' }],
    ['dock/draft-lines', { expected_revision: '0', sku: 'M4-FIXTURE-SKU', lot_code: 'M7-LOT', units: '21' }],
    ['dock/receive', { expected_revision: '1', receipt_reference: 'M7-IN' }],
    ['stock/load', { expected_revision: '2', destination: 'B4' }],
    ['stock/unload', { expected_revision: '3', source: 'B4', shipment_reference: shipment }],
  ] as const;
  for (const [endpoint, fields] of commands) {
    const response = await page.request.post(`${API_BASE_URL}/api/v1/${endpoint}/`, {
      headers: { Authorization: `Bearer ${access}` },
      data: { ...fields, code, request_key: crypto.randomUUID() },
    });
    expect(response.status(), endpoint).toBe(200);
  }

  const submissions: { key: string; reference: string }[] = [];
  await page.route('**/api/v1/stock/dispatch/', async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    const response = await route.fetch();
    expect(response.status()).toBe(200);
    submissions.push({
      key: route.request().postDataJSON().request_key as string,
      reference: (await response.json()).reference as string,
    });
    if (submissions.length === 1) return route.abort();
    return route.fulfill({ response });
  });

  await page.getByRole('tab', { name: 'Outbound' }).click();
  const article = page.getByRole('article', { name: code });
  await article.getByRole('button', { name: 'Dispatch pallet' }).click();
  await article.getByRole('button', { name: 'Confirm dispatch' }).dblclick();
  await expect(page.getByRole('button', { name: 'Retry submission' })).toBeVisible();
  expect(submissions).toHaveLength(1);
  await page.getByRole('button', { name: 'Retry submission' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Operation reference' })).toContainText(submissions[0]!.reference);
  expect(submissions).toEqual([submissions[0], submissions[0]]);
  await expect(article).toHaveCount(0);
});

test('a transfer form retains the revision the operator confirmed across map polling', async ({ page, browser }) => {
  await enableSouthPlacement(browser);
  const code = 'M7-BROWSER-STALE';
  await page.goto('/?location=B4');
  await expect(page.getByRole('heading', { name: 'Warehouse map' })).toBeVisible();
  const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
  async function command(endpoint: string, fields: object) {
    const response = await page.request.post(`${API_BASE_URL}/api/v1/${endpoint}/`, {
      headers: { Authorization: `Bearer ${access}` },
      data: { ...fields, code, request_key: crypto.randomUUID() },
    });
    expect(response.status(), endpoint).toBe(200);
  }
  await command('dock/drafts', { receipt_reference: 'M7-STALE-IN', category_code: 'DEMO_GENERAL' });
  await command('dock/draft-lines', { expected_revision: '0', sku: 'M4-FIXTURE-SKU', lot_code: 'M7-STALE', units: '6' });
  await command('dock/receive', { expected_revision: '1', receipt_reference: 'M7-STALE-IN' });
  await command('stock/load', { expected_revision: '2', destination: 'B4' });
  await page.reload();
  await page.getByRole('button', { name: 'Transfer pallet' }).click();
  await page.getByLabel('Destination rack').fill('D4');

  // Complete both writes before the next map response so the same form instance observes the newer revision.
  let pollingHeld = true;
  let releasePolling: () => void = () => {};
  const pollingRelease = new Promise<void>((resolve) => { releasePolling = resolve; });
  await page.route('**/api/v1/warehouse/map/', async (route) => {
    if (pollingHeld) await pollingRelease;
    return route.continue();
  });
  const refreshed = page.waitForResponse(async (response) => {
    if (!response.url().endsWith('/api/v1/warehouse/map/') || !response.ok()) return false;
    const data = await response.json();
    return data.cells.some((cell: { code: string; pallet?: { revision: string } }) =>
      cell.code === 'B4' && cell.pallet?.revision === '5');
  });
  try {
    await command('stock/transfer', { expected_revision: '3', source: 'B4', destination: 'C4' });
    await command('stock/transfer', { expected_revision: '4', source: 'C4', destination: 'B4' });
  } finally {
    pollingHeld = false;
    releasePolling();
  }
  await refreshed;
  await page.getByRole('button', { name: 'Confirm transfer' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Rejection reference' })).toContainText('The pallet changed.');
  await expect(page.getByTestId('cell-B4')).toHaveAttribute('aria-label', new RegExp(code));
});
