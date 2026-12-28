import { readFile } from 'node:fs/promises';

import { devices } from '@playwright/test';

import { storageStatePath } from './support/env';
import { expect, test } from './support/fixtures';

test('Auditor reads reports and downloads the displayed scopes on a phone', async ({ browser, apiAs }) => {
  const technician = await apiAs('technician');
  const code = 'M10-REPORT-PALLET';
  const receipt = 'M10-REPORT-RECEIPT';
  const commands = [
    ['drafts', { code, receipt_reference: receipt, category_code: 'DEMO_GENERAL' }],
    ['draft-lines', { code, expected_revision: '0', sku: 'M4-FIXTURE-SKU', lot_code: 'M10-REPORT-LOT', units: '17' }],
    ['receive', { code, expected_revision: '1', receipt_reference: receipt }],
  ] as const;
  for (const [action, data] of commands) {
    const response = await technician.raw.post(`/api/v1/dock/${action}/`, {
      data: { ...data, request_key: crypto.randomUUID() },
    });
    expect(response.ok(), action).toBeTruthy();
  }
  const context = await browser.newContext({
    ...devices['Pixel 7'],
    storageState: storageStatePath('auditor'),
  });
  try {
    const page = await context.newPage();
    await page.goto('/dashboard');
    await expect(page.getByRole('heading', { name: 'Warehouse dashboard' })).toBeVisible();
    await expect(page.getByText(/occupied$/).first()).toBeVisible();
    await page.getByLabel('Inventory search').fill('M4-FIXTURE-SKU');
    await page.getByLabel('Movement location').fill('A1');
    await page.getByRole('button', { name: 'Apply filters' }).click();
    await expect(page.getByText(/Location A1/)).toBeVisible();
    await expect(page.getByRole('cell', { name: 'M10-REPORT-LOT', exact: true }).first()).toBeVisible();
    await page.getByText('Table', { exact: true }).click();
    await expect(page.getByRole('columnheader', { name: 'Movements', exact: true })).toBeVisible();
    for (const kind of ['inventory', 'movement']) {
      const downloadEvent = page.waitForEvent('download');
      await page.getByRole('button', { name: `Download ${kind} CSV` }).click();
      const download = await downloadEvent;
      const csv = await readFile(await download.path(), 'utf8');
      expect(csv).toContain('generated_at,');
      expect(csv).toContain(kind === 'inventory' ? 'search,M4-FIXTURE-SKU' : 'location,A1');
      expect(csv).toContain(kind === 'inventory' ? 'snapshot_at,' : 'start,');
    }
    const dimensions = await page.evaluate(() => ({
      content: document.documentElement.scrollWidth,
      viewport: document.documentElement.clientWidth,
    }));
    expect(dimensions.content).toBeLessThanOrEqual(dimensions.viewport);
  } finally {
    await context.close();
  }
});
