import { expect, test, type Page } from '@playwright/test';

const start = 'event: start\ndata: {"schema_version":1,"trace_id":"qa-trace"}\n\n';
const conversationId = 'a3a12a51-da49-44ac-9dea-4698d411c824';
function frame(event: string, payload: object) {
  return `event: ${event}\ndata: ${JSON.stringify(payload)}\n\n`;
}

async function session(page: Page, capabilities = ['knowledge.read']) {
  await page.route('**/api/v1/question-conversations?*', route =>
    route.fulfill({ json: { items: [], total: 0, offset: 0, limit: 20 } }));
  await page.route(/\/conversations(\?|$)/, route => route.request().method() === 'POST'
    ? route.fulfill({ status: 201, json: { id: conversationId, title: '', updated_at: new Date().toISOString() } })
    : route.fulfill({ json: { items: [], total: 0, offset: 0, limit: 20 } }));
  await page.route('**/retrieval-profiles', route => route.fulfill({ json: { items: [], can_manage: false } }));
  await page.route('**/api/v1/auth/session', route => route.fulfill({ json: {
    user: { id: 'member', username: '成员', capabilities }, csrf_token: 'browser-test',
  } }));
  await page.route('**/api/v1/health', route => route.fulfill({ json: { status: 'ok' } }));
  await page.route('**/api/v1/knowledge-bases?*', route => {
    const offset = new URL(route.request().url()).searchParams.get('offset');
    const items = offset === '0' ? [{ id: 'a', name: '研发' }] : [{ id: 'b', name: '财务' }];
    return route.fulfill({ json: { items, total: 2 } });
  });
}

test('opens with a right-side task list and adds a library from the bottom composer', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await session(page);
  await page.route('**/api/v1/question-conversations?*', route => route.fulfill({ json: {
    items: [{ id: conversationId, title: '历史费用问答', kb_id: 'b', kb_name: '财务', updated_at: '2026-12-09T06:00:00Z' }],
    total: 1, offset: 0, limit: 20,
  } }));
  await page.route(`**/b/conversations/${conversationId}/turns?*`, route => route.fulfill({ json: {
    items: [{ id: 'turn', question: '住宿限额', status: 'answered', answer: '五百元。', citations: [],
      retrieval: null, trace_id: 'qa-trace' }],
    total: 1, offset: 0, limit: 20,
  } }));
  await page.goto('/?view=questions');
  const tasks = page.getByRole('complementary', { name: '任务列表' });
  const composer = page.locator('.question-composer');
  const question = page.getByRole('textbox', { name: '问题', exact: true });
  await expect(tasks.getByRole('button', { name: /历史费用问答.*财务/ })).toBeVisible();
  await question.fill('保留这条草稿');
  await expect(composer.getByRole('button', { name: '提问' })).toBeDisabled();
  await composer.getByRole('combobox', { name: '添加知识库' }).press('ArrowDown');
  await page.locator('.ant-select-item-option').filter({ hasText: /^研发$/ }).click();
  await expect(page).toHaveURL(/kb=a/);
  await expect(question).toHaveValue('保留这条草稿');
  await expect(composer.getByRole('button', { name: '提问' })).toBeEnabled();
  const sideBox = (await tasks.boundingBox())!;
  const composerBox = (await composer.boundingBox())!;
  expect(sideBox.x).toBeGreaterThan(composerBox.x + composerBox.width);
  expect(composerBox.y + composerBox.height).toBeGreaterThan(850);
  await tasks.getByRole('button', { name: /历史费用问答.*财务/ }).click();
  await expect(page).toHaveURL(/kb=b.*conversation=/);
  await expect(page.getByText('五百元。')).toBeVisible();
  await expect(composer.getByText('本会话知识库 · 财务')).toBeVisible();
  await expect(composer.getByRole('combobox')).toHaveCount(0);
  await expect(page.locator('.question-header')).toContainText('检索范围 · 财务');

  await page.setViewportSize({ width: 740, height: 840 });
  const narrowTasks = (await tasks.boundingBox())!;
  const narrowComposer = (await composer.boundingBox())!;
  expect(narrowTasks.x).toBeGreaterThan(narrowComposer.x + narrowComposer.width);
  expect(narrowTasks.x + narrowTasks.width).toBeLessThanOrEqual(740);
  expect(narrowComposer.y + narrowComposer.height).toBeGreaterThan(800);

  await tasks.getByRole('button', { name: '新建会话' }).click();
  await expect(page).not.toHaveURL(/conversation=/);
  await expect(composer.getByRole('combobox', { name: '引用的知识库' })).toBeVisible();
  await expect(tasks.getByRole('button', { name: /历史费用问答.*财务/ })).toBeVisible();
  await expect(tasks.locator('.conversation-list li')).toHaveCount(1);
});

test('saved retrieval configuration is reused by search and questions', async ({ page }) => {
  await session(page);
  const profile = { id: 'p1', name: '费用检索', revision: 1, mode: 'hybrid', rerank: false,
    limit: 5, context_tokens: 2048, allow_fallback: true, max_rounds: 1 };
  let saved = false;
  let manager = true;
  await page.route('**/b/documents?*', route => route.fulfill({ json: { items: [{ id: 'doc' }], total: 1 } }));
  await page.route('**/b/retrieval-profiles', async route => {
    if (route.request().method() === 'POST') {
      const { id, revision, ...body } = profile;
      expect(route.request().postDataJSON()).toEqual(body);
      saved = true;
      return route.fulfill({ status: 201, json: profile });
    }
    const earlier = { ...profile, name: '历史配置', id: 'older', revision: 1 };
    return route.fulfill({ json: { items: saved ? [profile, earlier] : [], can_manage: manager } });
  });
  const retrieval = { profile_id: 'p1', mode: 'hybrid', effective_mode: 'keyword', rerank_status: 'skipped', rounds: 1 };
  await page.route('**/b/search', route => {
    expect(route.request().postDataJSON()).toEqual({ profile_id: 'p1', query: '费用' });
    return route.fulfill({ json: { items: [], rerank_status: 'skipped', retrieval } });
  });
  await page.route('**/b/questions', route => {
    expect(route.request().postDataJSON()).toEqual({ profile_id: 'older', question: '费用', conversation_id: conversationId });
    return route.fulfill({ contentType: 'text/event-stream', body: start + frame('done', { status: 'no_evidence', retrieval }) });
  });
  await page.goto('/?view=search&kb=b');
  await page.getByRole('button', { name: '新建检索配置' }).click();
  await page.getByLabel('配置名称').fill(profile.name);
  await page.getByRole('button', { name: '保存配置' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByLabel('检索内容').fill('费用');
  await page.getByRole('button', { name: '搜索', exact: true }).click();
  await expect(page.getByText('已降级为关键词检索', { exact: false })).toBeVisible();
  manager = false;
  await page.goto('/?view=questions&kb=b');
  await expect(page.getByText('费用检索 · v1')).toBeVisible();
  await expect(page.getByRole('button', { name: '新建检索配置' })).toHaveCount(0);
  await page.getByTitle('费用检索 · v1', { exact: true }).click();
  await page.locator('.ant-select-item-option').filter({ hasText: '历史配置 · v1' }).click();
  await expect(page.locator('.ant-select-selection-item').filter({ hasText: '历史配置 · v1' })).toBeVisible();
  await page.getByLabel('问题', { exact: true }).fill('费用');
  await page.getByRole('button', { name: '提问' }).click();
  await expect(page.getByText('已降级为关键词检索', { exact: false })).toBeVisible();
});

test('question route requires read capability', async ({ page }) => {
  await session(page, []);
  await page.goto('/?view=questions');
  await expect(page.getByText('当前账号没有此页面的访问权限。')).toBeVisible();
  await expect(page.getByLabel('问题', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('menuitem', { name: '知识问答' })).toHaveCount(0);
});

test('revoking an uncited input clears the displayed answer and the open citation', async ({ page }) => {
  await session(page);
  let revoked = false;
  const evidenceIds = ['g.c', 'g.d', 'g.uncited'];
  let checks = 0;
  await page.route('**/b/questions/evidence-check', async route => {
    expect(route.request().method()).toBe('POST');
    expect(route.request().postDataJSON()).toEqual({ evidence_ids: evidenceIds });
    checks++;
    await route.fulfill({ status: revoked ? 404 : 204 });
  });
  const citation = { number: 1, filename: '制度.md', citation_id: 'g.c', version_id: 'v', generation_id: 'g', chunk_id: 'c', location: {} };
  const second = { ...citation, number: 2, citation_id: 'g.d', chunk_id: 'd' };
  await page.route('**/b/citations/g.d', route => route.fulfill({ json: { filename: second.filename, chunk: {
    id: 'd', text: '补充条款', location: {}, ordinal: 2, heading_path: [],
  } } }));
  await page.route('**/b/citations/g.c', route => route.fulfill({ json: { filename: citation.filename, chunk: {
      id: 'c', text: '原文证据', location: {}, ordinal: 1, heading_path: ['费用'],
    } } }));
  await page.route('**/b/questions', async route => {
    expect(route.request().headers()['x-csrf-token']).toBe('browser-test');
    expect(route.request().postDataJSON()).toEqual({ question: '限额多少？', conversation_id: conversationId });
    await route.fulfill({ contentType: 'text/event-stream', body: start
      + frame('token', { text: '限额五百元。[1][2]' }) + frame('citation', citation) + frame('citation', second)
      + frame('done', { status: 'answered', trace_id: 'qa-trace', usage: null, evidence_ids: evidenceIds }) });
  });
  await page.goto('/?view=questions&kb=b');
  await page.getByLabel('问题', { exact: true }).fill('限额多少？');
  await page.getByRole('button', { name: '提问' }).click();
  await expect(page.getByText('限额五百元。')).toBeVisible();
  await expect(page.getByText('排查编号 · qa-trace')).toBeVisible();
  await page.getByRole('button', { name: '引用来源 [2]', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('补充条款');
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByRole('button', { name: '[1] 制度.md', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('原文证据');
  await expect.poll(() => checks).toBeGreaterThan(0);
  revoked = true;
  await expect(page.getByRole('dialog')).toHaveCount(0, { timeout: 15000 });
  await expect(page.getByText('限额五百元。')).toHaveCount(0);
  await expect(page.getByRole('button', { name: citation.filename })).toHaveCount(0);
});

test('cancelling permits a new question and an unfinished stream gives an interruption', async ({ page }) => {
  await session(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  let requests = 0;
  await page.route('**/a/questions', async route => {
    requests++;
    if (requests === 1) {
      await pending;
      await route.fulfill({ contentType: 'text/event-stream', body: start }).catch(() => {});
    } else {
      const terminal = requests === 2 ? frame('done', { status: 'no_evidence', trace_id: 'qa-trace', usage: null })
        : requests === 4 ? frame('error', { code: 'provider_unavailable', trace_id: 'qa-trace' }) : '';
      await route.fulfill({ contentType: 'text/event-stream', body: start + terminal });
    }
  });
  await page.goto('/?view=questions&kb=a');
  await page.getByLabel('问题', { exact: true }).fill('陌生问题');
  const ask = page.getByRole('button', { name: '提问' });
  await ask.click();
  await expect.poll(() => requests).toBe(1);
  await page.getByRole('button', { name: '取消' }).click();
  await expect(page.getByText('已取消本次提问。')).toBeVisible();
  await ask.click();
  await expect(page.getByText('我这边暂时还无法确认您问的情况。')).toBeVisible();
  release();
  await ask.click();
  await expect(page.getByText('连接中断，回答未完成。')).toBeVisible();
  await ask.click();
  await expect(page.getByText('生成服务暂不可用，请稍后重试。')).toBeVisible();
  expect(requests).toBe(4);
});
