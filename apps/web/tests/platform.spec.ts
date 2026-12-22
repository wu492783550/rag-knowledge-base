import { expect, test } from '@playwright/test';

test('document management lists libraries and opens files within the selected library', async ({ page }) => {
  await page.route('**/api/v1/auth/session', route => route.fulfill({ json: {
    user: { id: 'reader', username: '读者', capabilities: ['knowledge.read'] }, csrf_token: 'test',
  } }));
  await page.route('**/api/v1/knowledge-bases?*', route => route.fulfill({ json: { items: [
    { id: 'a', name: '技术规范', capabilities: ['knowledge.read'] },
    { id: 'b', name: '操作手册', capabilities: ['knowledge.read'] },
  ], total: 2 } }));
  for (const [id, name, filename] of [['a', '技术规范', '规范.md'], ['b', '操作手册', '手册.pdf']]) {
    await page.route(`**/knowledge-bases/${id}`, route => route.fulfill({ json: { id, name, capabilities: ['knowledge.read'] } }));
    await page.route(`**/knowledge-bases/${id}/documents?*`, route => route.fulfill({ json: {
      items: [{ id, filename }], total: 1,
    } }));
  }
  await page.goto('/');
  await page.getByRole('menuitem', { name: '文档管理' }).click();
  await expect(page.getByRole('columnheader', { name: '文档库名称' })).toBeVisible();
  await expect(page.getByRole('row', { name: /技术规范/ })).toBeVisible();
  await expect(page.getByRole('row', { name: /操作手册/ })).toBeVisible();
  await page.getByRole('button', { name: '操作手册' }).click();
  await expect(page.getByRole('button', { name: '手册.pdf' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: '手册.pdf' })).toBeVisible();
  await expect(page.getByRole('button', { name: '规范.md' })).toHaveCount(0);
  await page.getByRole('button', { name: '返回文档库列表' }).click();
  await page.getByRole('button', { name: '技术规范' }).click();
  await expect(page.getByRole('button', { name: '规范.md' })).toBeVisible();
  await page.getByRole('menuitem', { name: '文档管理' }).click();
  await expect(page.getByRole('columnheader', { name: '文档库名称' })).toBeVisible();
});

test('home shortcuts preserve the selected library and task filter across page tabs', async ({ page }) => {
  await page.route('**/api/v1/auth/session', route => route.fulfill({ json: {
    user: { id: 'maintainer', username: '维护者', capabilities: ['knowledge.read', 'models.manage'] }, csrf_token: 'test',
  } }));
  await page.route('**/api/v1/knowledge-bases?*', route => route.fulfill({ json: { items: [
    { id: 'a', name: '技术规范', capabilities: ['knowledge.maintain'] },
    { id: 'b', name: '操作手册', capabilities: ['knowledge.read'] },
  ], total: 2 } }));
  await page.route('**/api/v1/knowledge-bases/a/documents?*', route => route.fulfill({ json: { items: [
    { id: 'd1', filename: '待核对.pdf', ingestion_status: 'review_required' },
    { id: 'd2', filename: '已就绪.md', ingestion_status: 'preview_ready' },
  ], total: 2 } }));
  await page.route('**/api/v1/model-configs', route => route.fulfill({ json: [] }));
  await page.goto('/');
  await expect(page.getByRole('row', { name: /操作手册/ }).getByText('上传文档')).toHaveCount(0);
  await page.getByRole('button', { name: '待复核任务' }).click();
  await expect(page.getByText('待核对.pdf')).toBeVisible();
  await expect(page.getByText('已就绪.md')).toHaveCount(0);
  await page.getByRole('menuitem', { name: 'AI 配置' }).click();
  await page.getByRole('menuitem', { name: '模型提供商' }).click();
  await page.getByRole('tab', { name: '模型测试' }).click();
  await expect(page.getByRole('button', { name: '测试连接' })).toBeDisabled();
  await page.getByRole('button', { name: '关闭模型提供商' }).click();
  await expect(page).toHaveURL(/view=jobs&kb=a&status=review_required/);
  await expect(page.getByRole('checkbox', { name: '仅待复核' })).toBeChecked();
  await page.getByRole('button', { name: '关闭处理任务' }).click();
  await expect(page.getByRole('heading', { name: '首页' })).toBeVisible();
});

test('task list reports the active publication even without an automatic publication record', async ({ page }) => {
  await page.route('**/api/v1/auth/session', route => route.fulfill({ json: {
    user: { id: 'reader', username: '读者', capabilities: ['knowledge.read'] }, csrf_token: 'test',
  } }));
  await page.route('**/knowledge-bases?*', route => route.fulfill({ json: {
    items: [{ id: 'a', name: '售后', capabilities: ['knowledge.read'] }], total: 1,
  } }));
  await page.route('**/knowledge-bases/a/documents?*', route => route.fulfill({ json: { items: [
    { id: 'd1', filename: '售后手册.docx', active_version_id: 'v1', first_publication_status: null },
    { id: 'd2', filename: '新手册.md', active_version_id: null },
  ], total: 2 } }));
  await page.goto('/?view=jobs&kb=a');
  await expect(page.getByRole('row', { name: /售后手册/ })).toContainText('已发布 · 可引用');
  await expect(page.getByRole('row', { name: /新手册/ })).toContainText('待发布');
});

test('mobile navigation exposes only authorized pages and closes after selection', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route('**/api/v1/auth/session', route => route.fulfill({ json: {
    user: { id: 'reader', username: '读者', capabilities: ['knowledge.read'] }, csrf_token: 'test',
  } }));
  await page.route('**/api/v1/knowledge-bases?*', route => route.fulfill({ json: { items: [], total: 0 } }));
  await page.goto('/');
  await page.getByRole('button', { name: '展开菜单' }).click();
  const menu = page.getByRole('dialog');
  await expect(menu.getByRole('menuitem', { name: 'AI 配置' })).toHaveCount(0);
  await menu.getByRole('menuitem', { name: '文档管理' }).click();
  await expect(menu).toBeHidden();
  await expect(page.getByRole('heading', { name: '文档管理' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.goto('/?view=models');
  await expect(page.getByText('当前账号没有此页面的访问权限。')).toBeVisible();
});
