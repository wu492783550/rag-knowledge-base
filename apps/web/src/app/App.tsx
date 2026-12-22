import { useEffect, useState, lazy, Suspense } from 'react';
import { Alert, Button, Card, Form, Input, Space, Spin, Tag, Typography } from 'antd';
import type { components } from '../api/generated/schema';
import { api, dataOf, setCsrfToken } from '../api/client';
import { ErrorNotice, useAction } from '../shared/requests';
import { messages as t } from '../shared/messages';
import { openPage, useRoute } from './route';
import { PlatformShell, routes } from './PlatformShell';
import { HomePage } from './HomePage';
const QuestionsPage = lazy(() => import('../features/questions/QuestionsPage'));
const KnowledgePage = lazy(() => import('../features/knowledge/KnowledgePage'));
const IdentityPage = lazy(() => import('../features/identity/IdentityPage'));
const KnowledgeFilesPage = lazy(() => import('../features/knowledge/KnowledgeFilesPage'));
const ModelConfigPage = lazy(() => import('../features/knowledge/ModelConfigPage'));
const RequestLogsPage = lazy(() => import('../features/request-logs/RequestLogsPage'));
type Session = components['schemas']['SessionView'];
type LoginInput = components['schemas']['LoginInput'];
const loginDefaults = window.location.origin === 'http://127.0.0.1:18080'
  ? { username: 'admin' } : undefined;

async function requestPasswordSave({ username, password }: LoginInput) {
  const { PasswordCredential } = window as Window & {
    PasswordCredential?: new (data: { id: string; password: string }) => Credential;
  };
  if (!PasswordCredential || !navigator.credentials?.store) return;
  try {
    await navigator.credentials.store(new PasswordCredential({ id: username, password }));
  } catch {
    // Password saving is optional and must not interrupt sign-in.
  }
}

export function App() {
  const [session, setSession] = useState<Session>();
  const [loading, setLoading] = useState(true);
  const [sessionError, setSessionError] = useState<unknown>();
  const [epoch, setEpoch] = useState(0);
  const [connected, setConnected] = useState(false);
  const action = useAction();
  const route = useRoute();
  const accept = (value?: Session) => { setCsrfToken(value?.csrf_token); setSession(value); setEpoch(n => n + 1); };
  useEffect(() => {
    const controller = new AbortController();
    const expire = () => accept();
    window.addEventListener('session-expired', expire);
    void api.GET('/api/v1/auth/session', { signal: controller.signal }).then(dataOf).then(value => {
      if (!controller.signal.aborted) accept(value);
    }).catch(error => { if (!controller.signal.aborted) setSessionError(error); }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    void api.GET('/api/v1/health', { signal: controller.signal }).then(dataOf).then(value => {
      if (!controller.signal.aborted) setConnected(value.status === 'ok');
    }).catch(() => { if (!controller.signal.aborted) setConnected(false); });
    return () => { controller.abort(); window.removeEventListener('session-expired', expire); };
  }, []);
  const allowed = routes.find(item => item.key === route.view && (!item.capability || session?.user.capabilities.includes(item.capability)));
  const connection = <Tag color={connected ? 'success' : 'default'}>{connected ? t.connected : t.disconnected}</Tag>;
  if (session) return <PlatformShell key={session.user.id + ':' + epoch} capabilities={session.user.capabilities}
    account={<Space>{connection}<span>{session.user.username}</span><Button loading={action.busy} onClick={() => void action.run(async signal => {
      await api.POST('/api/v1/auth/logout', { signal }); accept(); openPage('home'); document.title = t.brand;
    })}>{t.signOut}</Button></Space>}>
    <ErrorNotice error={action.error} />
    {!allowed ? <Alert type="warning" message={t.denied} /> : <Suspense fallback={<Spin aria-label={t.loading} />}>
          {route.view === 'home' ? <HomePage capabilities={session.user.capabilities} />
            : route.view === 'knowledge' ? <KnowledgePage key={route.kb ?? 'list'} user={session.user} />
            : ['files', 'jobs', 'search'].includes(route.view) ? <KnowledgeFilesPage key={route.view} view={route.view} />
            : route.view === 'questions' ? <QuestionsPage />
            : route.view === 'models' ? <ModelConfigPage />
            : route.view === 'request-logs' ? <RequestLogsPage />
            : <IdentityPage key={route.view} view={route.view === 'users' ? 'users' : 'groups'} user={session.user} />}
        </Suspense>}
  </PlatformShell>;
  return <div className="workspace"><header className="topbar"><span className="brand">{t.brand}</span>{connection}</header>
    <main><Typography.Title>{t.title}</Typography.Title><Typography.Paragraph>{t.intro}</Typography.Paragraph>
    {loading ? <Spin aria-label={t.loading} /> : <Card className="login-card" title={<h2>{t.login}</h2>}>
    <form name="login" method="post" autoComplete="on" onSubmit={event => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          const values = { username: String(fields.get('username')), password: String(fields.get('password')) };
          void action.run(async signal => {
          const value = dataOf(await api.POST('/api/v1/auth/login', { body: values, signal }));
          void requestPasswordSave(values);
          accept(value);
          setSessionError(undefined);
          });
        }}>
          <Form component={false} layout="vertical">
          <ErrorNotice error={action.error ?? (sessionError instanceof Error && !sessionError.message.includes('会话') ? sessionError : undefined)} />
          <Form.Item label={t.username} htmlFor="login_username">
            <Input id="login_username" defaultValue={loginDefaults?.username} required name="username" autoComplete="username" maxLength={100} />
          </Form.Item>
          <Form.Item label={t.password} htmlFor="login_password">
            <Input.Password id="login_password" required name="password" autoComplete="current-password" maxLength={1024} />
          </Form.Item>
          <Button type="primary" htmlType="submit" aria-label={t.signIn} loading={action.busy}>{t.signIn}</Button>
          </Form>
        </form>
      </Card>}</main></div>;
}
