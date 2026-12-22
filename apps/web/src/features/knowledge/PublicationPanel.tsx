import { useState } from 'react';
import { Alert, Button, Popconfirm, Select, Space, Tag, Typography } from 'antd';
import { api, dataOf } from '../../api/client';
import { messages as t } from '../../shared/messages';
import { ErrorNotice, useAction, useQuery } from '../../shared/requests';
import { labels as l } from './labels';

export function PublicationPanel({ version, document, onPublished }: {
  version: string; document: string; onPublished?: () => void;
}) {
  const [selected, setSelected] = useState<string>();
  const action = useAction();
  const generations = useQuery(async signal => dataOf(await api.GET('/api/v1/versions/{version_id}/index-generations', {
    signal, params: { path: { version_id: version } },
  })), [version], true);
  const publication = useQuery(async signal => dataOf(await api.GET('/api/v1/documents/{document_id}/publication', {
    signal, params: { path: { document_id: document } },
  })), [document], true);
  const index = generations.data?.find(row => row.id === selected) ?? generations.data?.[0];
  const retryable = index?.status === 'failed' && index.attempts < 3
    && index.error_code !== 'embedding_input_too_long' && index.error_code !== 'index_configuration_mismatch';
  return <div>
    <ErrorNotice error={generations.error ?? publication.error ?? action.error} />
    <p><Typography.Text strong>{l.activeVersion}</Typography.Text>{' '}
      {publication.data ? publication.data.version_id ?? l.unpublished : publication.loading ? t.loading : '—'}</p>
    {publication.data && !publication.data.version_id && <Typography.Paragraph type="secondary">
      {index?.status === 'ready' ? l.indexReadyToPublish : l.publicationRequired}
    </Typography.Paragraph>}
    <Space wrap>
      <Button loading={action.busy} disabled={index?.status === 'queued' || index?.status === 'building'}
        onClick={() => void action.run(async signal => {
        const row = dataOf(await api.POST('/api/v1/versions/{version_id}/index-generations', {
          signal, params: { path: { version_id: version } },
        }));
        setSelected(row.id); generations.refresh();
      })}>{l.buildIndex}</Button>
      {index && <Select aria-label={l.chooseIndex} value={index.id} style={{ width: 250 }}
        options={generations.data?.map(row => ({ value: row.id, label: (t.statuses[row.status] ?? row.status) + ' · ' + row.id.slice(0, 8) }))}
        onChange={setSelected} />}
      {index && publication.data?.generation_id === index.id && <Tag color="green">{l.currentIndexPublished}</Tag>}
      {retryable && <Button loading={action.busy} onClick={() => void action.run(async signal => {
        await api.POST('/api/v1/index-generations/{generation_id}/retry', {
          signal, params: { path: { generation_id: index.id } },
        });
        generations.refresh();
      })}>{t.retry}</Button>}
      {index?.status === 'ready' && publication.data && publication.data.generation_id !== index.id &&
        <Popconfirm title={l.publish} description={version} onConfirm={() => action.run(async signal => {
          dataOf(await api.PUT('/api/v1/documents/{document_id}/publication', {
            signal, params: { path: { document_id: document } },
            body: { generation_id: index.id, expected_generation_id: publication.data!.generation_id },
          }));
          publication.refresh();
          onPublished?.();
        })}><Button type="primary" loading={action.busy}>{l.publish}</Button></Popconfirm>}
    </Space>
    {index?.status === 'failed' && <Alert type="error" showIcon
      message={l.indexErrors[index.error_code ?? ''] ?? l.indexBuildFailed} />}
  </div>;
}
