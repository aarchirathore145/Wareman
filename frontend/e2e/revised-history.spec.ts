import { type Page } from '@playwright/test';

import { API_BASE_URL, storageStatePath } from './support/env';
import { expect, test } from './support/fixtures';

test.use({ storageState: storageStatePath('technician') });

async function stockCommand(page: Page, path: string, body: object, status = 200) {
  const access = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
  const response = await page.request.post(`${API_BASE_URL}/api/v1/${path}/`, {
    headers: { Authorization: `Bearer ${access}` },
    data: { ...body, request_key: crypto.randomUUID() },
  });
  expect(response.status(), path).toBe(status);
  return response.json();
}

test('scopes a dispatched timeline and exposes the authorized audit trace and movement details', async ({ page, browser }) => {
  const code = 'M9-HISTORY-PALLET';
  const shipment = 'M9-HISTORY-SHIPMENT';
  const timeline = `/history?code=${code}`;
  await page.goto(timeline);
  await expect(page.getByRole('heading', { name: 'Movement and audit history' })).toBeVisible();
  await stockCommand(page, 'dock/drafts', { code, receipt_reference: 'M9-IN', category_code: 'DEMO_GENERAL' });
  await stockCommand(page, 'dock/draft-lines', { code, expected_revision: '0', sku: 'M4-FIXTURE-SKU', lot_code: 'M9-LOT', units: '8' });
  await stockCommand(page, 'dock/receive', { code, expected_revision: '1', receipt_reference: 'M9-IN' });
  const opened = await stockCommand(page, 'stock-control/open-count', { code, expected_revision: '2' });
  const techAccess = await page.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access as string);
  const countResponse = await page.request.get(`${API_BASE_URL}/api/v1/stock-control/counts/?code=${code}`, {
    headers: { Authorization: `Bearer ${techAccess}` },
  });
  expect(countResponse.ok()).toBeTruthy();
  const count = (await countResponse.json()).results[0];
  const lot = count.lines[0].lot_id;
  await stockCommand(page, 'stock-control/submit-count', {
    code, count_id: opened.subject_id, lines: [{ lot_id: lot, units: '7' }],
  });
  const requested = await stockCommand(page, 'stock-control/request-adjustment', {
    code, expected_revision: '2', count_id: opened.subject_id, reason: 'Received one damaged unit',
    lines: [{ lot_id: lot, units: '-1' }],
  });

  const admin = await browser.newContext({ storageState: storageStatePath('admin') });
  const auditor = await browser.newContext({ storageState: storageStatePath('auditor') });
  try {
    const manager = await admin.newPage();
    await manager.goto('/history');
    await expect(manager.getByRole('tab', { name: 'Audit review' })).toBeVisible();
    await stockCommand(manager, 'stock-control/approve-adjustment', { code, adjustment_id: requested.subject_id });
    await stockCommand(manager, 'stock/load', { code, expected_revision: '3', destination: 'B2' });
    await stockCommand(manager, 'stock/unload', { code, expected_revision: '4', source: 'B2', shipment_reference: shipment });
    await page.reload();
    await expect(page.getByRole('cell', { name: 'Unload', exact: true })).toBeVisible();
    await expect(page.getByRole('tab', { name: 'Audit review' })).toHaveCount(0);
    const reject = await stockCommand(manager, 'stock/dispatch', {
      code, expected_revision: '5', shipment_reference: 'WRONG',
    }, 409);
    await stockCommand(manager, 'stock/dispatch', { code, expected_revision: '5', shipment_reference: shipment });

    await page.reload();
    await expect(page.getByRole('cell', { name: 'Receive', exact: true })).toBeVisible();
    await expect(page.getByRole('cell', { name: 'Unload', exact: true })).toHaveCount(0);
    await expect(page.getByRole('cell', { name: 'Dispatch', exact: true })).toHaveCount(0);

    const review = await auditor.newPage();
    await review.goto('/history');
    await review.getByRole('tab', { name: 'Warehouse movements' }).click();
    await review.getByLabel('Pallet code').fill(code);
    await review.getByRole('button', { name: 'Apply filters' }).click();
    const dispatchRow = review.getByRole('row').filter({ has: review.getByRole('cell', { name: 'Dispatch', exact: true }) });
    await dispatchRow.getByRole('button', { name: /Inspect movement/ }).click();
    await expect(review.getByRole('dialog')).toContainText(shipment);
    await expect(review.getByRole('dialog')).toContainText('Destination External');
    await review.keyboard.press('Escape');

    await review.getByRole('tab', { name: 'Audit review' }).click();
    await review.getByLabel('Rejection reference').fill(reject.error.reference);
    await review.getByRole('button', { name: 'Apply filters' }).click();
    await review.getByRole('row').filter({ hasText: 'rejected' }).getByRole('button', { name: /Inspect audit event/ }).click();
    await expect(review.getByRole('dialog')).toContainText(reject.error.reference);
    await expect(review.getByRole('dialog')).toContainText('The shipment reference does not match');
    await review.keyboard.press('Escape');

    await review.getByLabel('Rejection reference').clear();
    await review.getByLabel('Entity ID').fill(opened.subject_id);
    await review.getByLabel('Audit action').fill('submit_stock_count');
    await review.getByRole('button', { name: 'Apply filters' }).click();
    await review.getByRole('row').filter({ hasText: 'submit stock count' }).getByRole('button', { name: /Inspect audit event/ }).click();
    await review.getByRole('button', { name: 'View related history' }).click();
    await expect(review.getByRole('cell', { name: 'approve adjustment' })).toBeVisible();
  } finally {
    await admin.close();
    await auditor.close();
  }
});
