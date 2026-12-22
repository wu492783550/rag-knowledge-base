import { useCallback, useEffect, useState } from 'react';
import { Alert, Button, Card, Checkbox, Input, Modal, Select, Space, Table, Typography } from 'antd';
import { api, dataOf } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { navigate, openPage, useRoute } from '../../app/route';
import { messages as t } from '../../shared/messages';
import { ErrorNotice, QueryNotice, isDenied, useAction, useQuery } from '../../shared/requests';
import { ChunkContent, DocumentPanel, VersionPanel, chunkLocation, downloadVersion } from './DocumentPanel';
import { labels as l } from './labels';
import { KnowledgeBaseSelector } from './KnowledgeBaseSelector';
import { EditKnowledgeBase, KnowledgeSettingsPage } from './KnowledgeBaseForm';
import { KnowledgeLibraryTable } from './KnowledgeLibraryTable';
import { hasNoSearchableDocuments, useEmptyLibrary, modeOptions, RetrievalProfiles, RetrievalResult, useRetrievalProfiles } from './RetrievalProfiles';

type S = components['schemas'];
export default function KnowledgeFilesPage({ view }: { view: string }) {
  const { kb, editDocument, settings } = useRoute();
  return <>
    {!(view === 'files' && kb && (editDocument || settings)) && <Typography.Title level={2}>{view === 'search' ? l.searchTest : view === 'jobs' ? '处理任务' : '文档管理'}</Typography.Title>}
    {view === 'files' ? (kb ? <LibraryFiles key={kb} id={kb} />
      : <KnowledgeLibraryTable title={l.documentLibraries} nameLabel={l.libraryName} />)
      : <KnowledgeBaseSelector>{(id, maintain) => view === 'search' ? <SearchPanel key={id} kb={id} />
        : <TaskList key={id} kb={id} maintain={maintain} />}</KnowledgeBaseSelector>}
  </>;
}

function LibraryFiles({ id }: { id: string }) {
  const {settings, editDocument} = useRoute();
  const detail = useQuery(async signal => dataOf(await api.GET('/api/v1/knowledge-bases/{kb_id}', {
    signal, params: { path: { kb_id: id } },
  })), [id], true);
  return <Space direction="vertical" size="middle" className="full-width">
    {settings && detail.data?.capabilities.includes('knowledge.maintain') && <KnowledgeSettingsPage kb={detail.data}
      onClose={() => navigate({settings:undefined})} />}
    <div hidden={settings && detail.data?.capabilities.includes('knowledge.maintain')}>
    {!editDocument && <Button type="link" className="document-back" onClick={() => openPage('files')}>{l.backToLibraries}</Button>}
    <QueryNotice loading={detail.loading} error={detail.error} />
    {detail.data && <>
      {!editDocument && <div className="document-library-header"><Typography.Title level={3}>{detail.data.name}</Typography.Title>
        {detail.data.capabilities.includes('knowledge.maintain') &&
          <EditKnowledgeBase kb={detail.data} />}
      </div>}
      <DocumentPanel kb={detail.data} fileList />
    </>}
    </div>
  </Space>;
}

function TaskList({ kb, maintain }: { kb: string; maintain: boolean }) {
  const { page } = useRoute();
  const review = new URLSearchParams(window.location.search).get('status') === 'review_required';
  const [selected, select] = useState<string>();
  const files = useQuery(async signal => {
    const load = async (offset: number, limit: number) => dataOf(await api.GET('/api/v1/knowledge-bases/{kb_id}/documents', {
      signal, params: { path: { kb_id: kb }, query: { offset, limit } },
    }));
    if (!review) return load((page - 1) * 20, 20);
    const pending: S['DocumentView'][] = [];
    let offset = 0;
    for (;;) {
      const batch = await load(offset, 100);
      pending.push(...batch.items.filter(row => row.ingestion_status === 'review_required'));
      offset += batch.items.length;
      if (!batch.items.length || offset >= batch.total) break;
    }
    return { total: pending.length, items: pending.slice((page - 1) * 20, page * 20) };
  }, [kb, page, review], !review);
  const current = files.data?.items.find(row => row.id === selected);
  return <Card title="文档处理状态" extra={<Button onClick={files.refresh}>{t.refresh}</Button>}>
    <Checkbox className="file-filters" checked={review} onChange={e => {
      select(undefined); navigate({ status: e.target.checked ? 'review_required' : undefined, page: undefined });
    }}>仅待复核</Checkbox>
    <QueryNotice loading={files.loading} error={files.error} empty={files.data?.total === 0} />
    {files.data && <Table rowKey="id" dataSource={files.data.items} columns={[
      { title: l.filename, dataIndex: 'filename' },
      { title: '解析状态', render: (_, row) => t.statuses[row.ingestion_status ?? ''] ?? row.ingestion_status ?? '暂无任务' },
      { title: '发布状态', render: (_, row) => {
        const progress = row.ingestion_status === 'review_required'
          ? l.reviewBlocksPublication
          : row.first_publication_status === 'failed'
          ? l.publicationErrors[row.publication_error_code ?? ''] || l.firstPublicationFailed
          : row.first_publication_status === 'pending' ? l.publishingDocument : undefined;
        const published = row.active_version_id && (row.disabled ? l.publishedDisabled : l.publishedCitation);
        return [published, progress].filter(Boolean).join('；') || l.unpublished;
      } },
      { title: l.operation, render: (_, row) => <Button type="link" onClick={() => {
        navigate({ versionPage: undefined, chunkPage: undefined }); select(row.id);
      }}>查看任务</Button> },
    ]} pagination={{ current: page, pageSize: 20, total: files.data.total, onChange: value => navigate({ page: value }) }} />}
    {current && <Modal open width={1000} footer={null} title={current.filename} onCancel={() => select(undefined)}>
      <VersionPanel document={current} maintain={maintain} latestFirst onPublished={files.refresh} />
    </Modal>}
  </Card>;
}

function SearchPanel({ kb }: { kb: string }) {
  const { sourceVersion, sourceChunk } = useRoute();
  const [query, setQuery] = useState('');
  const [mode, setMode] = useState<'dense' | 'keyword' | 'hybrid'>('hybrid');
  const [result, setResult] = useState<S['SearchView']>();
  const results = result?.items;
  const skipped = hasNoSearchableDocuments(result?.retrieval?.execution);
  const emptyLibrary = useEmptyLibrary(kb, results?.length === 0 && !skipped);
  const noSearchableDocuments = skipped || emptyLibrary;
  const [rerank, setRerank] = useState(false);
  const profiles = useRetrievalProfiles(kb);
  const temporary = profiles.profileId === 'temporary';
  const action = useAction();
  const clearResults = useCallback(() => setResult(undefined), []);
  const search = () => void action.run(async signal => {
    setResult(undefined);
    const response = dataOf(await api.POST('/api/v1/knowledge-bases/{kb_id}/search', {
      signal, params: { path: { kb_id: kb } }, body: { query: query.trim(),
        ...(temporary ? { mode, limit: 5, rerank } : profiles.profileId ? { profile_id: profiles.profileId } : {}) },
    }));
    setResult(response);
  });
  return <>
    <RetrievalProfiles profiles={profiles} temporaryOption mode={mode} rerank={rerank} disabled={action.busy} />
    <Space.Compact block>
      <Input aria-label={l.query} value={query} maxLength={4096} placeholder={l.query}
        onChange={event => setQuery(event.target.value)} onPressEnter={() => profiles.data && query.trim() && search()} />
      {temporary && <Select aria-label={l.searchTest} value={mode} onChange={setMode} options={modeOptions} />}
      <Button type="primary" loading={action.busy} disabled={!profiles.data || !query.trim()} onClick={search}>{l.search}</Button>
    </Space.Compact>
    {temporary && <Checkbox checked={rerank} onChange={event => setRerank(event.target.checked)}>{l.enableRerank}</Checkbox>}
    <ErrorNotice error={action.error} />
    <div className="search-results">
      <RetrievalResult value={result?.retrieval && { ...result.retrieval, noSearchableDocuments: skipped }} />
      {result?.rerank_status === 'unavailable' && <Alert type="warning" showIcon message={l.rerankUnavailable} />}
      {results?.length === 0 && <Typography.Text type="secondary">
        {noSearchableDocuments ? t.questions.noSearchableDocuments : t.empty}
      </Typography.Text>}
      {!isDenied(action.error) && results?.map(hit => <Card key={hit.chunk_id} size="small">
        <pre className="chunk-text">{hit.text}</pre>
        <Button type="link" onClick={() => navigate({
          sourceVersion: hit.version_id, sourceChunk: hit.chunk_id,
        })}>{l.locateSource}</Button>
        <Button type="link" onClick={() => void action.run(async signal => {
          try { await downloadVersion(hit.version_id, hit.version_id, signal); }
          catch (error) { if (isDenied(error)) setResult(undefined); throw error; }
        })}>{t.source}</Button>
        <Typography.Text type="secondary">{hit.version_id}</Typography.Text>
      </Card>)}
    </div>
    {sourceVersion && sourceChunk && <SourcePreview key={`${sourceVersion}:${sourceChunk}`}
      kb={kb} version={sourceVersion} chunk={sourceChunk} onDenied={clearResults} />}
  </>;
}

function SourcePreview({ kb, version, chunk, onDenied }: {
  kb: string; version: string; chunk: string; onDenied: () => void;
}) {
  const source = useQuery(async signal => dataOf(await api.GET(
    '/api/v1/knowledge-bases/{kb_id}/versions/{version_id}/chunks/{chunk_id}',
    { signal, params: { path: { kb_id: kb, version_id: version, chunk_id: chunk } } },
  )), [kb, version, chunk], true);
  const download = useAction();
  const denied = isDenied(source.error) || isDenied(download.error);
  useEffect(() => {
    if (denied) onDenied();
  }, [denied, onDenied]);
  const located = denied ? undefined : source.data;
  return <Modal open width={920} title={t.documentPreview} footer={null}
    styles={{ body: { maxHeight: '70vh', overflowY: 'auto' } }}
    onCancel={() => navigate({ sourceVersion: undefined, sourceChunk: undefined })}>
    <QueryNotice loading={source.loading} error={source.error} />
    <ErrorNotice error={download.error} />
    {located && <>
      <Typography.Title level={4}>{located.filename}</Typography.Title>
      <Typography.Paragraph type="secondary">{l.hitVersion} · {version}</Typography.Paragraph>
      <Typography.Paragraph>{chunkLocation(located.chunk) || l.sourceWithoutPosition}</Typography.Paragraph>
      <ChunkContent row={located.chunk} />
      <Button loading={download.busy} onClick={() => void download.run(
        signal => downloadVersion(version, located.filename, signal),
      )}>{t.source}</Button>
    </>}
  </Modal>;
}
