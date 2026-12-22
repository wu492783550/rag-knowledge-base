import { Button, Card, Popconfirm, Space, Typography } from 'antd';
import type { components } from '../../api/generated/schema';
import { api, dataOf } from '../../api/client';
import { ErrorNotice, QueryNotice, useAction, useQuery } from '../../shared/requests';
import { messages as t } from '../../shared/messages';
import { navigate, useRoute } from '../../app/route';
import { RetrievalProfiles, useRetrievalProfiles } from './RetrievalProfiles';
import { DocumentPanel } from './DocumentPanel';
import { GrantsPanel } from './GrantsPanel';
import { EditKnowledgeBase, KnowledgeSettingsPage } from './KnowledgeBaseForm';
import { CreateKnowledgeBase } from './CreateKnowledgeBase';
import { KnowledgeLibraryTable } from './KnowledgeLibraryTable';
type Schemas = components['schemas'];
export default function KnowledgePage({ user }: { user: Schemas['UserView'] }) {
  const route = useRoute();
  return route.kb ? <KnowledgeDetail id={route.kb} user={user} /> : <KnowledgeList user={user} />;
}
function KnowledgeList({ user }: { user: Schemas['UserView'] }) {
  const route = useRoute();
  if (user.capabilities.includes('knowledge.create') && route.createLibrary) return <CreateKnowledgeBase />;
  return <Space direction="vertical" size="large" className="full-width">
    {user.capabilities.includes('knowledge.create') &&
      <Button type="primary" onClick={() => navigate({ create: 1 })}>{t.createKB}</Button>}
    <KnowledgeLibraryTable title={t.knowledge} nameLabel={t.name} />
  </Space>;
}
function LibraryProfiles({ kb }: { kb: string }) {
  const profiles = useRetrievalProfiles(kb);
  return <Card title="检索策略"><RetrievalProfiles profiles={profiles} mode="hybrid" rerank={false} /></Card>;
}
function KnowledgeDetail({ id, user }: { id: string; user: Schemas['UserView'] }) {
  const details = useQuery(async signal => dataOf(await api.GET('/api/v1/knowledge-bases/{kb_id}', { signal, params: { path: { kb_id: id } } })), [id], true);
  const action = useAction();
  const kb = details.data;
  const {settings} = useRoute();
  if (settings && kb?.capabilities.includes('knowledge.maintain')) return <KnowledgeSettingsPage kb={kb}
    onSaved={details.refresh} onClose={() => navigate({settings:undefined})} />;
  return <Space direction="vertical" size="large" className="full-width">
    <Button onClick={() => navigate({ view: 'knowledge', kb: undefined, page: undefined })}>{t.back}</Button>
    <QueryNotice loading={details.loading} error={details.error} />
    <ErrorNotice error={action.error} />
    {kb && <>
      <Card title={<Typography.Title level={2}>{kb.name}</Typography.Title>} extra={kb.capabilities.includes('knowledge.maintain') && <Space>
        <EditKnowledgeBase kb={kb} onSaved={details.refresh} />
        <Popconfirm title={`${t.delete}「${kb.name}」`} description={t.deleteHint} onConfirm={() => action.run(async signal => {
          await api.DELETE('/api/v1/knowledge-bases/{kb_id}', { signal, params: { path: { kb_id: id } } }); navigate({ view: 'knowledge', kb: undefined, page: undefined });
        })}><Button danger loading={action.busy}>{t.delete}</Button></Popconfirm>
      </Space>}>
        <p>{kb.description}</p><p className="muted">{t.previewHint}</p>
      </Card>
      {kb.capabilities.includes('knowledge.grants') && <GrantsPanel kb={kb} user={user} onSaved={details.refresh} />}
      <LibraryProfiles kb={kb.id} />
      <DocumentPanel kb={kb} />
    </>}
  </Space>;
}

