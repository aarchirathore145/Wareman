import type { Page } from '@playwright/test';

import { API_BASE_URL, credentials, storageStatePath, uniqueSuffix } from './support/env';
import { expect, test } from './support/fixtures';
import { LoginPage } from './support/pages';

test.use({ storageState: storageStatePath('admin') });

async function openRowAction(page: Page, username: string, action: string) {
  await page.getByRole('button', { name: `Actions for ${username}` }).click();
  await page.getByRole('menuitem', { name: action }).click();
}

test('admin manages a user from creation to removed access', async ({ page, browser }) => {
  const username = `e2e_${uniqueSuffix().toLowerCase()}`;
  const email = `${username}@example.test`;
  const firstPassword = `First-${uniqueSuffix()}`;
  const secondPassword = `Second-${uniqueSuffix()}`;

  // 1. Create a technician.
  await page.goto('/users');
  await page.getByRole('button', { name: 'New user' }).click();
  const create = page.getByRole('dialog', { name: 'Create user' });
  await create.getByLabel('Username').fill(username);
  await create.getByLabel('Email').fill(email);
  await create.getByRole('textbox', { name: 'Password', exact: true }).fill(firstPassword);
  await create.getByLabel('Confirm password').fill(firstPassword);
  await create.getByRole('button', { name: 'Create user' }).click();
  const row = page.getByTestId(`user-row-${username}`);
  await expect(row).toContainText('Technician');
  await expect(row).toContainText('Active');

  // 2. The new user can sign in and gets technician capabilities.
  // Explicitly empty: `test.use({ storageState })` also applies to browser.newContext().
  const userContext = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  try {
    const userPage = await userContext.newPage();
    await userPage.goto('/login');
    await new LoginPage(userPage).signIn(email, firstPassword);
    await expect(userPage.getByRole('button', { name: 'Load pallet', exact: true })).toBeVisible();

    // 3. Resetting the password signs them out everywhere.
    await openRowAction(page, username, 'Reset password');
    const reset = page.getByRole('dialog', { name: `Reset password for ${username}` });
    await reset.getByLabel('New password').fill(secondPassword);
    await reset.getByLabel('Confirm password').fill(secondPassword);
    await reset.getByRole('button', { name: 'Set password' }).click();
    await expect(reset).toBeHidden();

    await userPage.reload();
    await expect(userPage).toHaveURL(/\/login$/);
    const login = new LoginPage(userPage);
    await login.signIn(email, firstPassword);
    await expect(login.error).toContainText('No active account');
    await login.signIn(email, secondPassword);
    await expect(userPage.getByRole('heading', { name: 'Warehouse map' })).toBeVisible();

    // Updating the role changes the permissions of the existing session.
    await openRowAction(page, username, 'Edit role / name');
    const edit = page.getByRole('dialog', { name: `Edit ${username}` });
    await edit.getByLabel('Role').click();
    await page.getByRole('option', { name: /^Auditor/ }).click();
    await edit.getByRole('button', { name: 'Save' }).click();
    await expect(row).toContainText('Auditor');
    await userPage.goto('/');
    await expect(userPage.getByTestId('current-role')).toHaveText('Auditor');
    await expect(userPage.getByRole('button', { name: 'Load pallet', exact: true })).toHaveCount(0);
    await userPage.getByRole('link', { name: 'Auditor dashboard' }).click();
    await expect(userPage.getByRole('heading', { name: 'Auditor dashboard' })).toBeVisible();

    // Removing access takes effect immediately, and the account is kept.
    await openRowAction(page, username, 'Remove access');
    await page.getByRole('dialog', { name: 'Remove access' }).getByRole('button', { name: 'Remove access' }).click();
    await expect(row).toContainText('Access removed');

    await userPage.reload();
    await expect(userPage).toHaveURL(/\/login$/);
    await login.signIn(email, secondPassword);
    await expect(login.error).toContainText('No active account');

    await openRowAction(page, username, 'Restore access');
    await page.getByRole('dialog', { name: 'Restore access' }).getByRole('button', { name: 'Restore access' }).click();
    await expect(row).toContainText('Active');
    await login.signIn(email, secondPassword);
    await expect(userPage.getByRole('heading', { name: 'Auditor dashboard' })).toBeVisible();
  } finally {
    await userContext.close();
  }
});

test('the UI reports the final active Administrator safeguard', async ({ page }) => {
  await page.goto('/users');
  const row = page.getByTestId(/^user-row-/).filter({ hasText: credentials('admin').email });
  await row.getByRole('button', { name: /^Actions for/ }).click();
  await page.getByRole('menuitem', { name: 'Remove access' }).click();
  const confirm = page.getByRole('dialog', { name: 'Remove access' });
  await confirm.getByRole('button', { name: 'Remove access' }).click();
  await expect(confirm.getByRole('alert')).toContainText('Keep at least one active Administrator.');
  await expect(row).toContainText('Active');
});

test('a demoted Administrator loses account management on the existing login', async ({ page, browser }) => {
  const username = `admin_${uniqueSuffix().toLowerCase()}`;
  const email = `${username}@example.test`;
  const password = `Account-${uniqueSuffix()}`;
  await page.goto('/users');
  await page.getByRole('button', { name: 'New user' }).click();
  const create = page.getByRole('dialog', { name: 'Create user' });
  await create.getByLabel('Username').fill(username);
  await create.getByLabel('Email').fill(email);
  await create.getByRole('textbox', { name: 'Password', exact: true }).fill(password);
  await create.getByLabel('Confirm password').fill(password);
  await create.getByLabel('Role').click();
  await page.getByRole('option', { name: /^Administrator/ }).click();
  await create.getByRole('button', { name: 'Create user' }).click();
  const row = page.getByTestId(`user-row-${username}`);
  await expect(row).toBeVisible();

  const context = await browser.newContext({ storageState: { cookies: [], origins: [] } });
  try {
    const subject = await context.newPage();
    await subject.goto('/users');
    await new LoginPage(subject).signIn(email, password);
    await expect(subject.getByRole('button', { name: 'New user' })).toBeVisible();
    const access = await subject.evaluate(() => JSON.parse(localStorage.getItem('wms.session')!).access);

    await openRowAction(page, username, 'Edit role / name');
    const edit = page.getByRole('dialog', { name: `Edit ${username}` });
    await edit.getByLabel('Role').click();
    await page.getByRole('option', { name: /^Technician/ }).click();
    await edit.getByRole('button', { name: 'Save' }).click();
    await expect(row).toContainText('Technician');

    const denied = await subject.request.get(`${API_BASE_URL}/api/v1/users/`, {
      headers: { Authorization: `Bearer ${access}` },
    });
    expect(denied.status()).toBe(403);
    await subject.reload();
    await expect(subject.getByRole('heading', { name: /don.t have access/ })).toBeVisible();
    await expect(subject.getByTestId('current-role')).toHaveText('Technician');
  } finally {
    await context.close();
  }
});
