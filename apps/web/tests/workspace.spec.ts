import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import type { components } from '../src/api/generated/schema';

type Schemas = components['schemas'];
// Error-context snapshots must not retain secret form values after a failure.
test.afterEach(async ({ page }) => {
  await page.locator('input[type="password"]').evaluateAll(inputs => {
    for (const input of inputs) if (input instanceof HTMLInputElement) input.value = '';
  }).catch(() => {});
});
function credentials() {
  const raw: unknown = JSON.parse(readFileSync(new URL('../../../.local/p1-e2e.json', import.meta.url), 'utf8').replace(/^\uFEFF/, ''));
  if (!raw || typeof raw !== 'object' || !('username' in raw) || !('password' in raw) || typeof raw.username !== 'string' || typeof raw.password !== 'string') throw new Error('Missing private P1 browser credentials');
  return { username: raw.username, password: raw.password };
}

test('anonymous visitors see a login form and no protected content', async ({ page }) => {
  await page.goto('/?view=users');
  await expect(page.getByRole('heading', { name: '登录知识库' })).toBeVisible();
  await expect(page.getByLabel('用户名')).toBeVisible();
  await expect(page.getByLabel('密码', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '创建用户', exact: true })).toHaveCount(0);
});

test('administrator looks up a request by trace and keeps the filter on reload', async ({ page }) => {
  const admin = credentials();
  await page.goto('/?view=request-logs');
  await expect(page.getByRole('heading', { name: '登录知识库' })).toBeVisible();
  await page.getByLabel('用户名').fill(admin.username);
  await page.getByLabel('密码', { exact: true }).fill(admin.password);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.getByRole('menuitem', { name: '请求日志' })).toBeVisible();
  const health = await page.request.get('/api/v1/health');
  const trace = health.headers()['x-trace-id'];
  expect(trace).toMatch(/^[a-f0-9]{32}$/);
  await page.getByLabel('追踪编号').fill(trace);
  await page.getByRole('button', { name: '查询', exact: true }).click();
  await expect(page.getByRole('table')).toContainText('/api/v1/health');
  await expect(page.getByTitle(trace)).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`logTrace=${trace}`));
  await page.reload();
  await expect(page.getByLabel('追踪编号')).toHaveValue(trace);
  await expect(page.getByTitle(trace)).toBeVisible();
});

test('a saved profile revision drives both search and question requests', async ({ page }) => {
  const admin = credentials();
  const kbName = `检索配置验收-${Date.now()}`;
  await page.goto('/?view=knowledge');
  await page.getByLabel('用户名').fill(admin.username);
  await page.getByLabel('密码', { exact: true }).fill(admin.password);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await page.getByRole('button', { name: '创建知识库', exact: true }).click();
  await page.getByRole('button', { name: '创建空知识库', exact: true }).click();
  await page.getByLabel('名称', { exact: true }).fill(kbName);
  await page.getByRole('button', { name: '下一步' }).click();
  await page.getByLabel('每轮召回条数（Top-K）').fill('9');
  await page.getByLabel('最大检索轮数').fill('2');
  await page.getByRole('button', { name: '创建知识库', exact: true }).click();
  await page.getByRole('button', { name: '知识库详情' }).click();
  await expect(page).toHaveURL(/[?&]kb=/);
  const kb = new URL(page.url()).searchParams.get('kb');
  await page.goto(`/?view=questions&kb=${kb}`);
  await expect(page.getByText('默认检索配置 · v1', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '新建检索配置' }).click();
  await page.getByLabel('配置名称').fill('关键词核对');
  const create = page.waitForResponse(response => response.url().endsWith('/retrieval-profiles')
    && response.request().method() === 'POST');
  await page.getByRole('button', { name: '保存配置' }).click();
  const created = await create;
  expect(created.ok()).toBeTruthy();
  const profile = await created.json();
  expect(profile).toMatchObject({ limit: 9, max_rounds: 2 });
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByLabel('问题', { exact: true }).fill('当前制度？');
  await page.getByRole('button', { name: '本次检索参数' }).click();
  await expect(page.getByLabel('每轮召回条数（Top-K）')).toHaveAttribute('placeholder', '9');
  await page.getByLabel('每轮召回条数（Top-K）').fill('7');
  await page.getByLabel('最大检索轮数').fill('1');
  const question = page.waitForRequest(request => request.url().endsWith('/questions') && request.method() === 'POST');
  await page.getByRole('button', { name: '提问' }).click();
  expect((await question).postDataJSON()).toEqual({ question: '当前制度？', profile_id: profile.id,
    conversation_id: expect.any(String), retrieval_overrides: { limit: 7, max_rounds: 1 } });
  const unpublished = '当前知识库没有你可检索的已发布文档。文档完成索引并发布后才能用于检索和问答。';
  await expect(page.getByText(unpublished)).toBeVisible();
  await page.getByText('本次召回结果', { exact: true }).click();
  await expect(page.getByText('本轮没有当前可查看的片段')).toBeVisible();
  await expect(page).toHaveURL(/conversation=/);
  const savedConversation = new URL(page.url()).searchParams.get('conversation');
  await page.getByRole('button', { name: '新建会话' }).click();
  await expect(page.getByText(unpublished)).toHaveCount(0);
  await expect(page.getByLabel('问题', { exact: true })).toBeEmpty();
  await page.reload();
  await page.locator('.conversation-list button').filter({ hasText: '当前制度？' }).filter({ hasText: kbName }).click();
  await expect(page).toHaveURL(new RegExp(`conversation=${savedConversation}`));
  await expect(page.getByText(unpublished)).toBeVisible();
  await page.getByRole('button', { name: '查看文件和发布状态' }).click();
  await expect(page).toHaveURL(/view=files/);
  await expect(page.getByRole('heading', { name: '文档管理' })).toBeVisible();
  await page.goto(`/?view=search&kb=${kb}`);
  await expect(page.getByText(`关键词核对 · v${profile.revision}`)).toBeVisible();
  await page.getByLabel('检索内容').fill('当前制度');
  const search = page.waitForResponse(response => response.url().endsWith('/search') && response.request().method() === 'POST');
  await page.getByRole('button', { name: '搜索', exact: true }).click();
  const result = await search;
  expect(result.ok()).toBeTruthy();
  expect((await result.json()).retrieval.profile_id).toBe(profile.id);
  await expect(page.getByText(unpublished)).toBeVisible();
  const trace = result.headers()['x-trace-id'];
  await page.goto(`/?view=request-logs&logTrace=${trace}`);
  await expect(page.getByTitle(trace)).toBeVisible();
  await page.getByRole('button', { name: '展开行' }).click();
  await expect(page.getByText(`检索配置 v${profile.revision} · ${profile.id}`, { exact: false })).toBeVisible();
});

test('browser builds, publishes, searches and rolls back a document', async ({ page }) => {
  test.skip(!process.env.RAG_TEST_BROWSER_RETRIEVAL, 'requires isolated retrieval configuration');
  test.setTimeout(120_000);
  const admin = credentials();
  await page.goto('/?view=knowledge');
  await page.getByLabel('用户名').fill(admin.username);
  await page.getByLabel('密码', { exact: true }).fill(admin.password);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await page.getByRole('button', { name: '创建知识库', exact: true }).click();
  await page.getByRole('button', { name: '创建空知识库', exact: true }).click();
  await page.getByLabel('名称', { exact: true }).fill(`发布验收-${Date.now()}`);
  await page.getByRole('button', { name: '下一步' }).click();
  await page.getByRole('button', { name: '创建知识库', exact: true }).click();
  await page.getByRole('button', { name: '知识库详情' }).click();
  await expect(page).toHaveURL(/[?&]kb=/);
  const kb = new URL(page.url()).searchParams.get('kb');
  const versions: string[] = [];
  for (const amount of [500, 800]) {
    await page.getByLabel('选择文档文件').setInputFiles({
      name: 'publish-rollback.md', mimeType: 'text/markdown',
      buffer: Buffer.from(`# 报销制度\n\n住宿报销限额为 ${amount} 元。`),
    });
    const response = page.waitForResponse(r => r.url().endsWith(`/${kb}/documents`) && r.request().method() === 'POST');
    await page.getByRole('button', { name: '上传文档', exact: true }).click();
    const upload: Schemas['UploadView'] = await (await response).json();
    versions.push(upload.version_id);
    await page.goto(`/?view=files&kb=${kb}`);
    const file = page.getByRole('row', { name: /publish-rollback.md/ });
    await expect(file).toContainText(upload.version_id, { timeout: 55_000 });
    await expect(file).toContainText('\u5df2\u53d1\u5e03 \u00b7 \u53ef\u5f15\u7528');
    await page.goto(`/?kb=${kb}`);
  }
  await page.goto(`/?view=search&kb=${kb}`);
  await page.getByLabel('检索内容').fill('住宿报销限额');
  await page.locator('.ant-select').filter({ has: page.getByRole('combobox', { name: '检索配置', exact: true }) }).click();
  await page.getByText('临时检索参数', { exact: true }).click();
  await page.getByRole('checkbox', { name: '使用重排' }).check();
  await page.getByRole('button', { name: '搜索', exact: true }).click();
  await expect(page.locator('.search-results .chunk-text')).toContainText('800 元');
  await expect(page.getByText('重排不可用，已按检索排序显示结果。')).toBeVisible();
  await page.goto(`/?kb=${kb}`);
  await page.getByRole('button', { name: 'publish-rollback.md', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await dialog.locator('.ant-select').filter({ has: page.getByRole('combobox', { name: '版本', exact: true }) }).click();
  await page.getByTitle(new RegExp(versions[0])).click();
  await dialog.getByRole('tab', { name: '版本与发布' }).click();
  await dialog.getByRole('button', { name: '发布或回滚至此索引', exact: true }).click();
  await page.getByRole('button', { name: '确定', exact: true }).click();
  await expect(dialog.getByRole('button', { name: '发布或回滚至此索引', exact: true })).toHaveCount(0);
  await page.goto(`/?view=search&kb=${kb}`);
  await page.getByLabel('检索内容').fill('住宿报销限额');
  await page.getByRole('button', { name: '搜索', exact: true }).click();
  await expect(page.locator('.search-results .chunk-text')).toContainText('500 元');
});

test('uploading the same file resumes its cancelled processing', async ({ page }) => {
  const admin = credentials();
  await page.goto('/?view=knowledge');
  await page.getByLabel('用户名').fill(admin.username);
  await page.getByLabel('密码', { exact: true }).fill(admin.password);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await page.getByRole('button', { name: '创建知识库', exact: true }).click();
  await page.getByRole('button', { name: '创建空知识库', exact: true }).click();
  await page.getByLabel('名称', { exact: true }).fill(`重传验收-${Date.now()}`);
  await page.getByRole('button', { name: '下一步' }).click();
  await page.getByRole('button', { name: '创建知识库', exact: true }).click();
  await page.getByRole('button', { name: '知识库详情' }).click();
  await expect(page).toHaveURL(/[?&]kb=/);
  const kb = new URL(page.url()).searchParams.get('kb');
  const documents = `/api/v1/knowledge-bases/${kb}/documents`;
  const session: Schemas['SessionView'] = await (await page.request.get('/api/v1/auth/session')).json();
  await page.route(`**${documents}`, async route => {
    if (route.request().method() !== 'POST') return route.continue();
    const uploaded = await route.fetch();
    const body: Schemas['UploadView'] = await uploaded.json();
    const cancelled = await page.request.post(`/api/v1/jobs/${body.job_id}/cancel`, {
      headers: { 'X-CSRF-Token': session.csrf_token },
    });
    await route.fulfill({ response: uploaded, headers: {
      ...uploaded.headers(), 'x-test-cancel-status': String(cancelled.status()),
    } });
  });
  await page.getByLabel('选择文档文件').setInputFiles({
    name: 'resume.md', mimeType: 'text/markdown', buffer: Buffer.from('# 重新处理\n\n示例文档正文。'),
  });
  const upload = page.getByRole('button', { name: '上传文档', exact: true });
  const [first] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith(documents) && response.request().method() === 'POST'),
    upload.click(),
  ]);
  expect(first.headers()['x-test-cancel-status']).toBe('200');
  await page.unroute(`**${documents}`);
  const saved: Schemas['UploadView'] = await first.json();
  await expect(page.getByRole('button', { name: '重新处理', exact: true })).toBeVisible();
  const [restarted] = await Promise.all([
    page.waitForResponse(response => response.url().endsWith(`/jobs/${saved.job_id}/retry`)),
    upload.click(),
  ]);
  expect(restarted.status()).toBe(200);
  expect((await restarted.json()).version_id).toBe(saved.version_id);
  await page.getByRole('button', { name: '分块预览', exact: true }).click({ timeout: 30_000 });
  await expect(page.locator('.chunk-text').first()).toContainText('示例文档正文');
});

test('real login, knowledge upload, idempotency, safe preview, ACL revocation and logout', async ({ page, browser }) => {
  test.setTimeout(120_000);
  const admin = credentials();
  const unique = `${Date.now()}`;
  const filename = `browser-${unique}.md`;
  const text = '# 知识库验收\n\n温度上限为 25 °C。型号 KB-42，单位 kg。\n\n<script>window.__unsafePreview = true</script>\n'
    + Array.from({ length: 25 }, (_, i) => `\n\n## 第 ${i + 1} 节\n\n${'型号 KB-42 的温度为 25 °C，质量单位 kg。'.repeat(80)}`).join('');
  await page.goto('/?view=knowledge');
  await page.getByLabel('用户名').fill(admin.username);
  await page.getByLabel('密码', { exact: true }).fill(admin.password);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.getByRole('button', { name: '退出登录' })).toBeVisible();
  await page.getByRole('button', { name: '创建知识库', exact: true }).click();
  await page.getByRole('button', { name: '创建空知识库', exact: true }).click();
  await page.getByLabel('名称', { exact: true }).fill(`浏览器知识库-${unique}`);
  await page.getByLabel('说明', { exact: true }).fill('真实 MySQL / S3 / Celery 管理闭环验证');
  await page.getByRole('button', { name: '下一步' }).click();
  await page.getByRole('button', { name: '创建知识库', exact: true }).click();
  await page.getByRole('button', { name: '知识库详情' }).click();
  await expect(page.getByRole('heading', { name: `浏览器知识库-${unique}` })).toBeVisible();
  const kbId = new URL(page.url()).searchParams.get('kb');
  expect(kbId).toBeTruthy();
  await page.getByLabel('选择文档文件').setInputFiles({ name: filename, mimeType: 'text/markdown', buffer: Buffer.from(text) });
  const uploadResponse = page.waitForResponse(r => r.url().endsWith(`/knowledge-bases/${kbId}/documents`) && r.request().method() === 'POST');
  await page.getByRole('button', { name: '上传文档', exact: true }).click();
  const firstResponse = await uploadResponse;
  expect(firstResponse.status()).toBe(202);
  const first: Schemas['UploadView'] = await firstResponse.json();
  await expect(page.getByRole('status').filter({ hasText: '分块已就绪' })).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: '分块预览', exact: true }).click();
  await expect(page.locator('.chunk-text').first()).toContainText('KB-42');
  expect(await page.evaluate(() => '__unsafePreview' in window)).toBe(false);
  const duplicateResponse = page.waitForResponse(r => r.url().endsWith(`/knowledge-bases/${kbId}/documents`) && r.request().method() === 'POST');
  await page.getByRole('button', { name: '上传文档', exact: true }).click();
  const repeated = await duplicateResponse;
  expect(repeated.status()).toBe(202);
  const duplicate: Schemas['UploadView'] = await repeated.json();
  expect(duplicate.document_id).toBe(first.document_id);
  expect(duplicate.version_id).toBe(first.version_id);
  expect(duplicate.job_id).toBe(first.job_id);
  const downloadEvent = page.waitForEvent('download');
  await page.getByRole('button', { name: '下载原文', exact: true }).click();
  const download = await downloadEvent;
  expect(download.suggestedFilename()).toBe(filename);
  const downloadPath = await download.path();
  expect(readFileSync(downloadPath!, 'utf8')).toBe(text);

  await page.locator('.ant-pagination-item-2').click();
  await expect(page).toHaveURL(/chunkPage=2/);
  await expect(page.locator('.chunk-text').first()).toContainText('KB-42');

  // Same filename with different contents must follow the newly created candidate,
  // rather than the oldest completed job returned by the ascending version list.
  const secondText = '# 第二版验收\n\n新型号 KB-84，新温度上限 30 °C。\n';
  const fileInput = page.getByLabel('选择文档文件');
  await expect(fileInput).toBeEnabled();
  await fileInput.setInputFiles([]);
  await fileInput.setInputFiles({ name: filename, mimeType: 'text/markdown', buffer: Buffer.from(secondText) });
  const [secondResponse] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith(`/knowledge-bases/${kbId}/documents`) && r.request().method() === 'POST'),
    page.getByRole('button', { name: '上传文档', exact: true }).click(),
  ]);
  expect(secondResponse.status()).toBe(202);
  const second: Schemas['UploadView'] = await secondResponse.json();
  expect(new URL(page.url()).searchParams.get('chunkPage')).toBeNull();
  expect(second.document_id).toBe(first.document_id);
  expect(second.version_id).not.toBe(first.version_id);
  expect(second.job_id).not.toBe(first.job_id);
  await expect(page.locator('.ant-select-selection-item').filter({ hasText: second.version_id })).toBeVisible();
  await expect(page.locator('.chunk-text')).toHaveCount(0);
  await expect(page.getByRole('status').filter({ hasText: '分块已就绪' })).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: '分块预览', exact: true }).click();
  await expect(page.locator('.chunk-text').first()).toContainText('KB-84');
  await expect(page.locator('.chunk-text').first()).not.toContainText('KB-42');
  await page.waitForResponse(r => r.url().endsWith(`/jobs/${second.job_id}`) && r.request().method() === 'GET', { timeout: 5_000 });
  await expect(page.locator('.ant-select-selection-item').filter({ hasText: second.version_id })).toBeVisible();
  // Explicit historical selection remains available after following a new upload.
  await page.locator('.ant-select').filter({ has: page.getByRole('combobox', { name: '版本', exact: true }) }).click();
  await page.getByTitle(new RegExp(first.version_id)).click();
  await page.getByRole('button', { name: '分块预览', exact: true }).click();
  await expect(page.locator('.chunk-text').first()).toContainText('KB-42');

  const sessionResponse = await page.request.get('/api/v1/auth/session');
  const session: Schemas['SessionView'] = await sessionResponse.json();
  const headers = { 'X-CSRF-Token': session.csrf_token, Origin: 'http://127.0.0.1:15173' };
  const member = { username: `browser-member-${unique}`, password: `Isolated-${unique}-Password`, role: 'member' };
  const memberResponse = await page.request.post('/api/v1/users', { data: member, headers });
  expect(memberResponse.status()).toBe(201);
  const memberView: Schemas['UserView'] = await memberResponse.json();
  const groupResponse = await page.request.post('/api/v1/groups', { data: { name: `browser-group-${unique}` }, headers });
  expect(groupResponse.status()).toBe(201);
  const group: Schemas['GroupView'] = await groupResponse.json();
  const membersUrl = `/api/v1/groups/${group.id}/members`;
  const added = await page.request.put(membersUrl, {
    data: { revision: group.revision, member_ids: [memberView.id] }, headers,
  });
  expect(added.ok()).toBe(true);
  const grantsUrl = `/api/v1/knowledge-bases/${kbId}/grants`;
  const snapshot = await (await page.request.get(grantsUrl)).json();
  expect((await page.request.put(grantsUrl, { data: { revision: snapshot.revision, grants: [
    { subject_type: 'user', subject_id: session.user.id, access: 'maintain' },
    { subject_type: 'group', subject_id: group.id, access: 'read' },
  ] }, headers })).ok()).toBe(true);
  const memberContext = await browser.newContext();
  const memberPage = await memberContext.newPage();
  try {
    await memberPage.goto('http://127.0.0.1:15173/');
    await memberPage.getByLabel('用户名').fill(member.username);
    await memberPage.getByLabel('密码', { exact: true }).fill(member.password);
    await memberPage.getByRole('button', { name: '登录', exact: true }).click();
    await memberPage.getByRole('button', { name: `浏览器知识库-${unique}`, exact: true }).click();
    await expect(memberPage.getByRole('heading', { name: `浏览器知识库-${unique}` })).toBeVisible();
    await expect(memberPage.getByRole('button', { name: '上传文档', exact: true })).toHaveCount(0);
    expect((await memberPage.request.get('/api/v1/users')).status()).toBe(403);
    // Opening a different document must not inherit an empty historical/chunk page.
    await memberPage.goto(`http://127.0.0.1:15173/?kb=${kbId}&versionPage=2&chunkPage=2`);
    await memberPage.getByRole('button', { name: filename, exact: true }).click();
    const documentPreview = memberPage.getByRole('dialog', { name: `文档预览 · ${filename}`, exact: true });
    await expect(documentPreview).toBeVisible();
    expect(new URL(memberPage.url()).searchParams.get('versionPage')).toBeNull();
    expect(new URL(memberPage.url()).searchParams.get('chunkPage')).toBeNull();
    await expect(documentPreview.locator('.chunk-text').first()).toContainText('KB-42');
    await memberPage.goto(`http://127.0.0.1:15173/?view=files&kb=${kbId}`);
    await expect(memberPage.getByRole('heading', { name: '文档管理', exact: true })).toBeVisible();
    await memberPage.getByRole('button', { name: '预览', exact: true }).click();
    await expect(memberPage.getByRole('dialog').locator('.chunk-text').first()).toContainText('KB-42');
    const managedFile = page.getByRole('row').filter({ hasText: filename });
    await managedFile.getByRole('button', { name: '更多操作' }).click();
    await page.getByRole('menuitem', { name: '停用', exact: true }).click();
    await page.getByRole('button', { name: '确定', exact: true }).click();
    await expect(managedFile.getByText('已停用', { exact: true })).toBeVisible();
    await expect(memberPage.locator('.chunk-text')).toHaveCount(0, { timeout: 10_000 });
    await expect(memberPage.getByRole('dialog')).toHaveCount(0);
    expect((await memberPage.request.get(`/api/v1/versions/${first.version_id}/source`)).status()).toBe(404);
    await managedFile.getByRole('button', { name: '更多操作' }).click();
    await page.getByRole('menuitem', { name: '重新启用', exact: true }).click();
    await page.getByRole('button', { name: '确定', exact: true }).click();
    await expect(managedFile.getByText('已停用', {exact:true})).toHaveCount(0);
    await memberPage.getByRole('button', { name: '预览', exact: true }).click();
    await expect(memberPage.getByRole('dialog').locator('.chunk-text').first()).toContainText('KB-42');
    const firstChunks = await memberPage.request.get(`/api/v1/versions/${first.version_id}/chunks?offset=20`);
    expect(firstChunks.ok()).toBe(true);
    const candidates: { items: Schemas['ChunkView'][] } = await firstChunks.json();
    const hit = candidates.items.find(chunk => chunk.heading_path.length > 0)!;
    expect(hit).toBeDefined();
    // Exercise navigation with a fixed hit. The source request and ACL use the real API.
    await memberPage.route(`**/api/v1/knowledge-bases/${kbId}/search`, route => route.fulfill({ json: {
      items: [{
        chunk_id: hit.id, version_id: first.version_id, generation_id: 'test-generation',
        text: hit.text, score: 1, location: hit.location, source_url: `/api/v1/versions/${first.version_id}/source`,
      }],
      rerank_status: 'skipped',
      retrieval: { profile_id: null, revision: null, mode: 'hybrid', effective_mode: 'hybrid',
        rerank_status: 'skipped', rounds: 1, execution: [] },
    } satisfies Schemas['SearchView'] }));
    await memberPage.goto(`/?view=search&kb=${kbId}`);
    await memberPage.getByLabel('检索内容').fill('KB-42');
    await memberPage.getByRole('button', { name: '搜索', exact: true }).click();
    await memberPage.getByRole('button', { name: '定位来源', exact: true }).click();
    const sourceDialog = memberPage.getByRole('dialog', { name: '文档预览', exact: true });
    await expect(sourceDialog).toContainText(first.version_id);
    await expect(sourceDialog).toContainText(hit.heading_path.join(' / '));
    await expect(sourceDialog.locator('.chunk-text')).toHaveText(hit.text);
    await expect(memberPage).toHaveURL(new RegExp(`sourceChunk=${hit.id}`));
    await memberPage.reload();
    await expect(sourceDialog.locator('.chunk-text')).toHaveText(hit.text);
    expect((await page.request.put(`/api/v1/groups/${group.id}/members`, { data: { revision: (await added.json()).revision, member_ids: [] }, headers })).ok()).toBe(true);
    await expect(memberPage.locator('.chunk-text')).toHaveCount(0, { timeout: 10_000 });
    expect((await memberPage.request.get(`/api/v1/versions/${first.version_id}/chunks`)).status()).toBe(404);
    expect((await memberPage.request.get(`/api/v1/versions/${first.version_id}/source`)).status()).toBe(404);
    await memberPage.goto('http://127.0.0.1:15173/?view=users');
    await expect(memberPage.getByText('当前账号没有此页面的访问权限。')).toBeVisible();
  } finally { await memberContext.close(); }
  await page.getByRole('row').filter({ hasText: filename }).getByRole('button', { name: '更多操作' }).click();
  await page.getByRole('menuitem', { name:'删除', exact:true }).click();
  await page.getByRole('button', { name: '确定', exact: true }).click();
  await expect(page.getByRole('row').filter({ hasText: filename })).toHaveCount(0);
  const [replacementResponse] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith(`/knowledge-bases/${kbId}/documents`) && r.request().method() === 'POST'),
    page.getByRole('button', { name: '上传文档', exact: true }).click(),
  ]);
  expect(replacementResponse.status()).toBe(202);
  const replacement: Schemas['UploadView'] = await replacementResponse.json();
  expect(replacement.document_id).not.toBe(second.document_id);
  expect((await page.request.get(`/api/v1/versions/${second.version_id}/source`)).status()).toBe(404);
  const [replacementDownload] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: '下载原文', exact: true }).click(),
  ]);
  expect(readFileSync(await replacementDownload.path(), 'utf8')).toBe(secondText);
  await page.getByRole('button', { name: '退出登录' }).click();
  await expect(page.getByRole('heading', { name: '登录知识库' })).toBeVisible();
  expect((await page.request.get(`/api/v1/versions/${first.version_id}/chunks`)).status()).toBe(401);
});







test('file wizard and library settings persist retrieval choices', async ({ page }) => {
  const admin = credentials();
  const name = '向导验收-' + Date.now();
  await page.goto('/?view=knowledge&create=1');
  await page.getByLabel('用户名').fill(admin.username);
  await page.getByLabel('密码', { exact: true }).fill(admin.password);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  const sample = { name: name + '.md', mimeType: 'text/markdown', buffer: Buffer.from('设备保修期为两年。'.repeat(24)) };
  await page.getByLabel('选择文档文件').setInputFiles([sample, {
    ...sample, name: name + '-附件.md', buffer: Buffer.from('请保留原包装。'),
  }]);
  await expect(page.getByLabel('名称', { exact: true })).toHaveCount(0);
  await expect(page.locator('.source-files li')).toHaveCount(2);
  await page.getByRole('button', { name: '下一步' }).click();
  await page.getByRole('button', { name: '上一步' }).click();
  await page.getByRole('button', { name: '下一步' }).click();
  await page.getByRole('button', { name: '预览分块' }).click();
  await expect(page.locator('.segment-preview article')).toContainText('设备保修期为两年。');
  const upload = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/documents'));
  const preview = await page.locator('.segment-preview article p').allTextContents();
  await page.getByRole('button', { name: '创建并开始处理' }).click();
  const version = (await (await upload).json()).version_id;
  await expect(page.getByText('文档已提交处理')).toBeVisible();
  await page.getByRole('button', { name: '进入文档管理' }).click();
  await expect(page.getByRole('table')).toContainText(sample.name);
  await expect(page.getByRole('table')).toContainText(name + '-附件.md');
  await expect.poll(async () => {
    const response = await page.request.get('/api/v1/versions/' + version + '/chunks');
    return response.ok() ? (await response.json()).items.map((chunk: { text: string }) => chunk.text) : [];
  }, {timeout:30000}).toEqual(preview);
  await page.getByLabel('选择文档文件').setInputFiles(sample);
  await page.getByRole('button', { name: '知识库设置' }).click();
  const settings = page.getByRole('region', { name:'知识库设置' });
  await settings.getByLabel('每轮召回条数（Top-K）').fill('7');
  await settings.getByText('重排模型', {exact:true}).click();
  await expect(settings.getByRole('combobox', { name: '重排模型' })).toBeVisible();
  await settings.getByRole('button', { name: '保存', exact: true }).click();
  await expect(settings).toHaveCount(0);
  await expect(page.getByLabel('选择文档文件')).toHaveValue(new RegExp(name));
  await page.getByRole('button', { name: '知识库设置' }).click();
  await expect(settings.getByLabel('每轮召回条数（Top-K）')).toHaveValue('7');
  await expect(settings.getByRole('radio', { name: '重排模型' })).toBeChecked();
  await settings.getByRole('button', { name:'取消' }).click();
  const row = page.getByRole('row').filter({has:page.getByRole('button', {name:sample.name, exact:true})});
  await row.getByRole('button', {name:'编辑分段'}).click();
  const edit = page.locator('.document-segment-page');
  await expect(page).toHaveURL(/[?&]edit=/);
  await page.reload();
  await expect(page.locator('.side-navigation')).toBeHidden();
  await expect(edit.getByRole('combobox', {name:'向量模型'})).toBeDisabled();
  await edit.getByLabel('分段最大长度（字符）').fill('64');
  await edit.getByRole('button', {name:'知识库设置'}).click();
  await settings.getByRole('button', {name:'取消'}).click();
  await expect(edit.getByLabel('分段最大长度（字符）')).toHaveValue('64');
  await edit.getByRole('button', {name:'预览分块'}).click();
  await expect.poll(() => edit.locator('article').count()).toBeGreaterThan(1);
  const pieces = await edit.locator('article p').allTextContents();
  const save = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/documents'));
  await edit.getByRole('button', {name:'保存并处理'}).click();
  const submitted = await save;
  expect(submitted.status()).toBe(202);
  const updated = await submitted.json();
  expect(updated.version_id).not.toBe(version);
  await expect.poll(async () => {
    const result = await page.request.get('/api/v1/versions/' + updated.version_id + '/chunks');
    return result.ok() ? (await result.json()).items.slice(0,10).map((chunk:{text:string}) => chunk.text) : [];
  }, {timeout:30000}).toEqual(pieces);
  await row.getByRole('button', {name:'编辑分段'}).click();
  await expect(edit.getByLabel('分段最大长度（字符）')).toHaveValue('64');
  await edit.getByRole('button', {name:'取消'}).click();
});
