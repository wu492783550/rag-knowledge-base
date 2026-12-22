import { expect, test } from '@playwright/test';

test('group editor loads later candidates and reports a stale save', async ({ page }) => {
  const revision = 'a'.repeat(64);
  await page.route('**/api/v1/auth/session', route => route.fulfill({ json: {
    user: { id: 'admin', username: '管理员', capabilities: ['users.manage', 'groups.manage'] },
    csrf_token: 'test',
  } }));
  await page.route('**/api/v1/groups?*', route => route.fulfill({ json: {
    items: [{ id: 'group', name: '研发', member_ids: [], revision }], total: 1,
  } }));
  const users = Array.from({ length: 101 }, (_, i) => ({ id: String(i), username: '用户' + (i + 1) }));
  await page.route('**/api/v1/users?*', route => {
    const offset = Number(new URL(route.request().url()).searchParams.get('offset'));
    return route.fulfill({ json: { items: users.slice(offset, offset + 100), total: users.length } });
  });
  await page.route('**/api/v1/groups/group/members', route => route.fulfill({ status: 409, json: {} }));
  await page.goto('/?view=groups');
  await page.getByRole('combobox', { name: '组成员' }).fill('用户101');
  await page.locator('.ant-select-item-option-content').getByText('用户101', { exact: true }).or(
    page.locator('.ant-select-item-option-content').filter({ hasText: /^用户101$/ })
  ).last().click();
  const submitted = page.waitForRequest('**/api/v1/groups/group/members');
  await page.getByRole('button', { name: '保存成员' }).click();
  expect((await submitted).postDataJSON()).toEqual({ revision, member_ids: ['100'] });
  await expect(page.getByText(/提交冲突/)).toBeVisible();
});
