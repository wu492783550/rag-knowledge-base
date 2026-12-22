import { expect, test } from '@playwright/test';
import type { components } from '../src/api/generated/schema';

test('only successful sign-in asks the browser to save the password', async ({ page }) => {
  const username = 'password-manager-test';
  const password = 'synthetic-password-for-test';
  const session: components['schemas']['SessionView'] = {
    csrf_token: 'test-csrf',
    user: { id: 'test-user', username, role: 'member', capabilities: [] },
  };
  const attempts: { id: unknown; correctPassword: boolean }[] = [];
  await page.exposeFunction('recordPasswordSave', (attempt: (typeof attempts)[number]) => attempts.push(attempt));
  await page.addInitScript(expectedPassword => {
    Object.defineProperty(navigator.credentials, 'store', {
      value: async (credential: Credential & { password?: string }) => {
        await Reflect.get(window, 'recordPasswordSave')({
          id: credential.id, correctPassword: credential.password === expectedPassword,
        });
        throw new DOMException('Password saving declined in test', 'NotAllowedError');
      },
    });
  }, password);
  await page.route('**/api/v1/auth/session', route => route.fulfill({ status: 401 }));
  await page.route('**/api/v1/health', route => route.fulfill({ json: { status: 'ok' } }));
  await page.route('**/api/v1/auth/login', route => {
    const input: components['schemas']['LoginInput'] = route.request().postDataJSON();
    return input.username === username && input.password === password
      ? route.fulfill({ json: session })
      : route.fulfill({ status: 401, json: { error: { code: 'invalid_credentials' } } });
  });

  await page.goto('/');
  const usernameInput = page.getByLabel('用户名');
  const passwordInput = page.getByLabel('密码', { exact: true });
  const submit = page.getByRole('button', { name: '登录', exact: true });
  await expect(usernameInput).toHaveAttribute('name', 'username');
  await expect(usernameInput).toHaveAttribute('autocomplete', 'username');
  await expect(passwordInput).toHaveAttribute('name', 'password');
  await expect(passwordInput).toHaveAttribute('autocomplete', 'current-password');
  await usernameInput.fill(username);
  await passwordInput.fill('incorrect-password');
  await submit.click();
  await expect(page.getByRole('alert')).toHaveText('用户名或密码错误。');
  expect(attempts).toEqual([]);

  await passwordInput.fill(password);
  await submit.click();
  await expect(page.getByRole('button', { name: '退出登录' })).toBeVisible();
  await expect(passwordInput).toHaveCount(0);
  await expect.poll(() => attempts).toEqual([{ id: username, correctPassword: true }]);
});
