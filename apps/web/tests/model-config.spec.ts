import { expect, test } from '@playwright/test';

test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/auth/session', route => route.fulfill({ json: {
    user: { id: 'admin', username: '管理员', capabilities: ['models.manage'] }, csrf_token: 'browser-test',
  } }));
});

test('model configuration shows the three model types', async ({ page }) => {
  const endpoint = 'https://models.example/v1';
  await page.route('**/api/v1/model-configs', route => route.fulfill({ json: [{
    id: 'older-chat', purpose: 'generation', is_current: true, display_name: '工作区对话', model: 'another-model',
    provider: 'custom', revision: '1', endpoint, auth_mode: 'none', is_default: false,
  }, {
    id: 'chat', purpose: 'generation', is_current: true, display_name: '工作区对话', model: 'chat-model',
    provider: 'openai_compatible', revision: '1', endpoint, auth_mode: 'none', is_default: true,
  }, {
    id: 'chat-history', purpose: 'generation', is_current: false, display_name: '工作区对话旧版', model: 'chat-model',
    provider: 'openai_compatible', revision: '0', endpoint, auth_mode: 'none', is_default: false,
  }, {
    id: 'separate-chat', purpose: 'generation', is_current: true, display_name: '备用对话', model: 'backup-model',
    provider: 'custom', revision: '1', endpoint: 'https://backup.example/v1', auth_mode: 'none', is_default: false,
  }, {
    id: 'rerank', purpose: 'rerank', is_current: true, display_name: '本地重排', model: 'local-reranker',
    provider: 'ollama', revision: '1', endpoint, auth_mode: 'none', is_default: false,
  }] }));

  await page.goto('/?view=models');
  await expect(page.getByText('chat-model', { exact: true })).toHaveCount(1);
  await expect(page.getByText('工作区对话', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('radio', { name: '全部', exact: true })).toBeChecked();
  await expect(page.getByText('local-reranker', { exact: true })).toBeVisible();
  await page.getByRole('radiogroup').getByText('重排模型', { exact: true }).click();
  await expect(page.getByText('local-reranker', { exact: true })).toBeVisible();
  for (const name of ['对话模型', '向量模型', '重排模型']) {
    await expect(page.getByRole('radiogroup').getByText(name, { exact: true })).toBeVisible();
  }
  await page.getByRole('radiogroup').getByText('对话模型', { exact: true }).click();
  const serviceRow = page.getByRole('row').filter({ has: page.getByText(endpoint, { exact: true }) });
  await expect(serviceRow).toContainText('chat-model');
  await expect(serviceRow).toContainText('当前默认');
  await expect(page.getByRole('row', { name: /^备用对话/ })).toBeVisible();
  await expect(page.getByText(endpoint, { exact: true })).toHaveCount(1);
  await expect(page.getByRole('row', { name: /^another-model/ })).toHaveCount(0);
  await serviceRow.getByRole('button', { name: '展开同地址配置' }).click();
  await expect(page.getByRole('row', { name: /^another-model/ })).toBeVisible();
  await expect(page.getByText(endpoint, { exact: true })).toHaveCount(1);
  await expect(page.getByRole('row', { name: /工作区对话旧版/ })).toHaveCount(0);
  await page.getByRole('checkbox', { name: '显示历史配置' }).check();
  await expect(page.getByRole('row', { name: /工作区对话旧版/ })).toBeVisible();
  await page.getByRole('button', { name: '添加模型' }).click();
  await expect(page.getByRole('dialog')).toContainText('对话模型');
});

test('model connection failure shows the cause and trace ID', async ({ page }) => {
  await page.route('**/api/v1/model-configs', route => route.fulfill({ json: [{
    id: 'rerank', is_current: true, purpose: 'rerank', display_name: '重排测试', model: 'test-rerank', provider: 'custom',
    revision: 'v1', endpoint: 'http://localhost:9002/rerank', auth_mode: 'none',
  }] }));
  await page.route('**/api/v1/model-configs/rerank/test', route => route.fulfill({
    status: 503, json: { error: { code: 'model_connection_unreachable' }, trace_id: 'model-test-trace' },
  }));

  await page.goto('/?view=models');
  await page.getByRole('button', { name: '测试连接' }).click();
  await expect(page.getByText('无法连接模型服务。请检查服务地址、端口和网络连通性。 · 排查编号: model-test-trace')).toBeVisible();
  await page.getByRole('button', { name: '编辑模型' }).click();
  await expect(page.getByText('可填写服务基础地址或以 /rerank 结尾的完整接口地址。')).toBeVisible();
});

test('model configuration lets the user select the authentication mode', async ({ page }) => {
  const saved: unknown[] = [];
  await page.route('**/api/v1/model-configs', async route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: [] });
    const body = route.request().postDataJSON();
    saved.push(body);
    return route.fulfill({ status: 201, json: { id: 'chat', purpose: body.purpose } });
  });
  await page.goto('/?view=models');
  for (const key of ['', 'test-only-key']) {
    await page.getByRole('button', { name: '添加模型' }).click();
    const editor = page.getByRole('dialog');
    await editor.getByLabel(/服务地址 Base URL/).fill('http://localhost:9100/v1');
    await editor.getByLabel('接口模型名称').fill('chat-test');
    await expect(editor.getByLabel('模型修订号（选填）')).toHaveValue('');
    if (key) await editor.getByLabel('模型修订号（选填）').fill('v1');
    await expect(editor.getByRole('combobox', { name: '鉴权方式' })).toBeVisible();
    if (key) {
      await editor.getByText('无鉴权', { exact: true }).click();
      await page.getByText('Bearer API Key', { exact: true }).last().click();
      await editor.getByRole('button', { name: '保存模型' }).click();
      await expect(editor.getByText('请填写 API Key。', { exact: true })).toBeVisible();
      await editor.getByLabel('API Key', { exact: true }).fill(key);
    } else {
      await expect(editor.getByLabel('API Key（选填）')).toBeDisabled();
    }
    await editor.getByRole('button', { name: '保存模型' }).click();
    await expect(editor).toHaveCount(0);
  }
  expect(saved).toEqual([
    expect.objectContaining({ purpose: 'generation', auth_mode: 'none', revision: '未指定' }),
    expect.objectContaining({ purpose: 'generation', auth_mode: 'bearer', api_key: 'test-only-key', revision: 'v1' }),
  ]);
  expect(saved[0]).not.toHaveProperty('api_key');
});

test('editing a model keeps the saved API Key unless explicitly removed', async ({ page }) => {
  const profile = {
    id: 'chat', purpose: 'generation', is_current: true, display_name: '工作区对话', model: 'chat-model',
    provider: 'openai_compatible', revision: 'v1', endpoint: 'https://models.example/v1',
    auth_mode: 'bearer', has_api_key: true,
  };
  const saved: unknown[] = [];
  await page.route('**/api/v1/model-configs', async route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: [profile] });
    saved.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: profile });
  });
  await page.goto('/?view=models');
  for (const mode of ['keep', 'clear', 'new-endpoint']) {
    await page.getByRole('button', { name: '编辑模型' }).click();
    const editor = page.getByRole('dialog');
    await expect(editor.getByLabel('模型修订号（选填）')).toHaveValue('v1');
    await expect(editor.getByLabel('API Key（选填）')).toHaveValue('');
    if (mode === 'clear') {
      await editor.getByText('Bearer API Key', { exact: true }).click();
      await page.getByText('无鉴权', { exact: true }).last().click();
    }
    if (mode === 'new-endpoint') {
      await editor.getByLabel(/服务地址 Base URL/).fill('https://new.example/v1');
      await editor.getByRole('button', { name: '保存模型' }).click();
      await expect(editor.getByText('请填写 API Key。', { exact: true })).toBeVisible();
      await editor.getByLabel('API Key', { exact: true }).fill('new-test-key');
    }
    await editor.getByRole('button', { name: '保存模型' }).click();
    await expect(editor).toHaveCount(0);
  }
  expect(saved).toEqual([
    expect.objectContaining({ auth_mode: 'bearer', endpoint: profile.endpoint }),
    expect.objectContaining({ auth_mode: 'none', endpoint: profile.endpoint }),
    expect.objectContaining({ auth_mode: 'bearer', endpoint: 'https://new.example/v1', api_key: 'new-test-key' }),
  ]);
  expect(saved[0]).not.toHaveProperty('api_key');
  expect(saved[1]).not.toHaveProperty('api_key');
  expect(saved[0]).toHaveProperty('source_config_id', profile.id);
});
