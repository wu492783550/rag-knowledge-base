import { useCallback, useEffect, useRef, useState, type DependencyList } from 'react';
import { Alert, Empty, Spin } from 'antd';
import { ApiError, errorText } from '../api/client';
import { messages as t } from './messages';

export function useQuery<T>(load: (signal: AbortSignal) => Promise<T>, deps: DependencyList, poll = false) {
  const [state, setState] = useState<{ data?: T; loading: boolean; error?: unknown }>({ loading: true });
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    setState({ loading: true });
    async function run() {
      try {
        const data = await load(controller.signal);
        if (controller.signal.aborted) return;
        setState({ data, loading: false });
        if (poll) timer = setTimeout(() => void run(), 1500);
      } catch (error) {
        if (!controller.signal.aborted) setState({ loading: false, error });
      }
    }
    void run();
    return () => { controller.abort(); clearTimeout(timer); };
  // The caller declares all query inputs; subject changes remount the entire app.
  }, [...deps, revision, poll]);
  return { ...state, refresh: useCallback(() => setRevision(n => n + 1), []) };
}
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const active = useRef<AbortController | undefined>(undefined);
  useEffect(() => () => active.current?.abort(), []);
  const run = async (action: (signal: AbortSignal) => Promise<void>) => {
    if (active.current && !active.current.signal.aborted) return;
    const controller = new AbortController(); active.current = controller;
    setBusy(true); setError(undefined);
    try { await action(controller.signal); } catch (e) { if (!controller.signal.aborted) setError(e); } finally { active.current = undefined; setBusy(false); }
  };
  return { busy, error, run };
}
export function ErrorNotice({ error }: { error: unknown }) {
  return error ? <Alert role="alert" type="error" showIcon message={errorText(error)} /> : null;
}
export function QueryNotice({ loading, error, empty }: { loading: boolean; error?: unknown; empty?: boolean }) {
  if (loading) return <div className="query-status" role="status"><Spin /> {t.loading}</div>;
  if (error) return <ErrorNotice error={error} />;
  if (empty) return <Empty description={t.empty} />;
  return null;
}
export function isDenied(error: unknown) { return error instanceof ApiError && [401, 403, 404].includes(error.status); }
