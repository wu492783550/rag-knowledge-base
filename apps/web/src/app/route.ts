import { useEffect, useState } from 'react';
export function openSearch(search: string) {
  window.history.pushState(null, '', window.location.pathname + search);
  window.dispatchEvent(new PopStateEvent('popstate'));
}
export function openPage(view: string, kb?: string) {
  const query = new URLSearchParams({ view });
  if (kb) query.set('kb', kb);
  openSearch('?' + query.toString());
}
export function navigate(values: Record<string, string | number | undefined>) {
  const next = new URL(window.location.href);
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined) next.searchParams.delete(key); else next.searchParams.set(key, String(value));
  }
  window.history.pushState(null, '', next);
  window.dispatchEvent(new PopStateEvent('popstate'));
}
export function useRoute() {
  const [search, setSearch] = useState(window.location.search);
  useEffect(() => {
    const sync = () => setSearch(window.location.search);
    window.addEventListener('popstate', sync);
    return () => window.removeEventListener('popstate', sync);
  }, []);
  const query = new URLSearchParams(search);
  const number = (key: string) => {
    const value = Number(query.get(key) ?? 1);
    return Number.isSafeInteger(value) && value > 0 ? value : 1;
  };
  return {
    view: query.get('view') ?? (query.has('kb') ? 'knowledge' : 'home'), kb: query.get('kb'), page: number('page'),
    editDocument: query.get('edit'),
    settings: query.get('settings') === '1',
    createLibrary: query.get('create') === '1',
    conversation: query.get('conversation'),
    versionPage: number('versionPage'), chunkPage: number('chunkPage'),
    sourceVersion: query.get('sourceVersion'), sourceChunk: query.get('sourceChunk'),
    logTrace: query.get('logTrace') ?? '', logRoute: query.get('logRoute') ?? '',
    logMethod: query.get('logMethod') ?? '', logStatus: query.get('logStatus') ?? '',
    logUser: query.get('logUser') ?? '', logFrom: query.get('logFrom') ?? '',
    logTo: query.get('logTo') ?? '', logPage: number('logPage'),
  };
}
