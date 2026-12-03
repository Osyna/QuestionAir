import { test, expect, ADMIN_TOKEN } from './fixtures';

test('authors can edit, undo and preview a questionnaire', async ({ page }) => {
  await page.goto('/builder');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByLabel('Form ID').fill('builder_test');
  await page.getByLabel('Form title').fill('Builder test');
  await page.getByRole('button', { name: 'Add field' }).click();
  await page.getByLabel('Question prompt').fill('Your name');
  await page.getByRole('button', { name: 'Add field' }).click();
  await page.getByRole('button', { name: 'Move up' }).click();
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.getByRole('button', { name: /field_1.*Your name/ })).toBeVisible();
  await page.getByRole('button', { name: 'Preview', exact: true }).click();
  await expect(page.getByText('Your name').last()).toBeVisible();
});

test('deletion identifies references before removing a field', async ({ page }) => {
  await page.goto('/builder');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByRole('button', { name: 'Add field' }).click();
  await page.getByRole('button', { name: 'Add field' }).click();
  await page.getByLabel('Visibility condition (JSON)').fill('{"field":"field_1","op":"answered"}');
  await page.getByRole('button', { name: 'Apply visibility condition' }).click();
  await page.getByRole('button', { name: /field_1/ }).click();
  await page.getByRole('button', { name: 'Delete field' }).click();
  await expect(page.getByText('Cannot delete field_1.', { exact: false })).toContainText('fields[1].visible_when');
});

test('choice controls edit stable values and labels', async ({ page }) => {
  await page.goto('/builder');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByRole('button', { name: 'Add field' }).click();
  await page.getByLabel('Field type').selectOption('single');
  await page.getByLabel('Choice 1 value').fill('yes');
  await page.getByLabel('Choice 1 label').fill('Yes, please');
  await page.getByRole('button', { name: 'Add choice' }).click();
  await page.getByLabel('Choice 2 label').fill('No thanks');
  await page.getByRole('button', { name: 'Preview', exact: true }).click();
  await expect(page.getByText('Yes, please')).toBeVisible();
  await expect(page.getByText('No thanks')).toBeVisible();
});

test('imports, repairs, previews and publishes a branching form', async ({ page, request }) => {
  const definition = {
    schema_version: 2,
    id: 'builder_journey',
    title: 'Branching intake',
    fields: [
      { id: 'follow_up', type: 'single', prompt: 'Would you like to add details?', choices: [{ value: 'yes', label: 'Yes' }, { value: 'no', label: 'No' }] },
      { id: 'details', type: 'text', prompt: 'Your details', visible_when: { field: 'missing', op: 'eq', value: 'yes' } },
    ],
  };
  await page.goto('/builder');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByText('Import version 2 JSON').click();
  await page.getByLabel('Questionnaire JSON').fill(JSON.stringify(definition));
  await page.getByRole('button', { name: 'Import JSON' }).click();
  await page.getByLabel('Form title').fill('Edited title');
  await page.getByRole('button', { name: 'Undo' }).click();
  await expect(page.getByLabel('Form title')).toHaveValue('Branching intake');

  await page.getByRole('button', { name: 'Preview', exact: true }).click();
  const diagnostics = page.getByRole('region', { name: 'Definition diagnostics' });
  await expect(diagnostics).toBeVisible();
  await diagnostics.getByRole('button', { name: /fields\[1\]/ }).click();
  await expect(page.getByLabel('Question prompt')).toHaveValue('Your details');
  await page.getByLabel('Visibility condition (JSON)').fill(JSON.stringify({ field: 'follow_up', op: 'eq', value: 'yes' }));
  await page.getByRole('button', { name: 'Apply visibility condition' }).click();
  await page.getByRole('button', { name: 'Preview', exact: true }).click();
  const preview = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Preview', exact: true }) });
  await preview.getByRole('radio', { name: 'Yes' }).check();
  await preview.getByRole('button', { name: 'Next' }).click();
  await expect(preview.getByLabel('Your details')).toBeVisible();
  await preview.getByLabel('Your details').fill('Follow-up information');
  await preview.getByRole('button', { name: 'Next' }).click();
  await preview.getByRole('button', { name: 'Submit answers' }).click();
  await expect(preview.getByText('Response submitted')).toBeVisible();

  await page.getByRole('button', { name: 'Save draft' }).click();
  await expect(page.getByText(/Saved revision:/)).toBeVisible();
  const published = page.waitForResponse(response => response.url().endsWith('/publication') && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Publish saved revision' }).click();
  expect((await published).status()).toBe(201);
  const attempt = await request.post(`${process.env.QUESTIONAIR_E2E_API_URL}/api/v1/forms/builder_journey/attempts`, { data: {} });
  expect(attempt.status()).toBe(201);
  const created = await attempt.json();
  expect(created.state.current.id).toBe('follow_up');
});
