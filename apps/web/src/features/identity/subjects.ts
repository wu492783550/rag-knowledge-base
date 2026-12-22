import { api, dataOf } from '../../api/client';

async function allPages<T>(load: (offset: number) => Promise<{ items: T[]; total: number }>) {
  const items: T[] = [];
  for (;;) {
    const page = await load(items.length);
    items.push(...page.items);
    if (!page.items.length || items.length >= page.total) return items;
  }
}

export const listUsers = (signal: AbortSignal) => allPages(async offset =>
  dataOf(await api.GET('/api/v1/users', { signal, params: { query: { offset, limit: 100 } } })));

export const listGroups = (signal: AbortSignal) => allPages(async offset =>
  dataOf(await api.GET('/api/v1/groups', { signal, params: { query: { offset, limit: 100 } } })));
