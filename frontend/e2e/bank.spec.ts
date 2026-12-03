import { test, expect, ADMIN_TOKEN } from './fixtures';

test('authors search the bank and create a draft from a saved recipe', async ({ page }) => {
  await page.route('**/api/v1/forms?limit=1', route => route.fulfill({ json: { items: [], next_cursor: null } }));
  await page.route('**/api/v1/subjects', route => route.fulfill({ json: { items: ['Math'], next_cursor: null } }));
  await page.route('**/api/v1/tags', route => route.fulfill({ json: { items: ['algebra'], next_cursor: null } }));
  await page.route('**/api/v1/questions**', route => route.fulfill({ json: { items: [{ uid: 'one', question_text: 'Solve x', subject: 'Math', keywords: ['algebra'] }], next_cursor: null } }));
  await page.route('**/api/v1/recipes?*', route => route.fulfill({ json: { items: [], next_cursor: null } }));
  await page.route('**/api/v1/recipes', route => route.fulfill({ status: 201, json: route.request().postDataJSON() }));
  await page.route('**/api/v1/recipes/practice/drafts', route => route.fulfill({ status: 201, json: { form_id: 'quiz_1', revision: 'abc' } }));
  await page.goto('/bank');
  await page.getByLabel('Admin token').fill(ADMIN_TOKEN);
  await page.getByRole('button', { name: 'Unlock workspace' }).click();
  await page.getByLabel('Search questions').fill('Solve');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  await expect(page.getByText('Solve x')).toBeVisible();
  await page.getByLabel('Recipe ID').fill('practice');
  await page.getByLabel('Recipe title').fill('Practice');
  await page.getByRole('button', { name: 'Save recipe' }).click();
  await page.getByRole('button', { name: /create draft/i }).click();
  await expect(page.getByText(/quiz_1/)).toBeVisible();
});
