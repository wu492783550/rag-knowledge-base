import createClient from 'openapi-fetch';
import type { paths } from './generated/schema';
import { messages as t } from '../shared/messages';

let csrfToken: string | undefined;
export function setCsrfToken(token?: string) { csrfToken = token; }
export class ApiError extends Error {
  constructor(public status: number, public traceId?: string, public code?: string) {
    super(t.errors[code ?? ''] ?? t.errors[String(status)] ?? t.errors.default);
  }
}
export const api = createClient<paths>({ baseUrl: '', credentials: 'same-origin' });
api.use({
  onRequest({ request }) {
    if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method) && csrfToken) request.headers.set('X-CSRF-Token', csrfToken);
    return request;
  },
  async onResponse({ response, request }) {
    if (response.ok) return response;
    let code: string | undefined;
    let traceId = response.headers.get('x-trace-id') ?? undefined;
    try {
      const body: unknown = await response.clone().json();
      if (body && typeof body === 'object') {
        if ('trace_id' in body && typeof body.trace_id === 'string') traceId = body.trace_id;
        if ('error' in body && body.error && typeof body.error === 'object' && 'code' in body.error && typeof body.error.code === 'string') code = body.error.code;
      }
    } catch { /* Non-JSON proxy failures use the same safe message. */ }
    if (response.status === 401 && !request.url.endsWith('/auth/login')) window.dispatchEvent(new Event('session-expired'));
    throw new ApiError(response.status, traceId, code);
  },
});
export function dataOf<T>(result: { data?: T; response: Response }): T {
  if (result.data === undefined) throw new ApiError(result.response.status);
  return result.data;
}
export function errorText(error: unknown): string {
  return error instanceof ApiError ? `${error.message}${error.traceId ? ` · ${t.trace}: ${error.traceId}` : ''}` : t.errors.default;
}
