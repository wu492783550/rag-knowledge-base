import type { ReactNode } from 'react';
import { Button, Select, Space, Typography } from 'antd';
import { api, dataOf } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { navigate, useRoute } from '../../app/route';
import { ErrorNotice, useQuery } from '../../shared/requests';
import { labels as l } from './labels';

type S = components['schemas'];
export function useKnowledgeBases() {
  const route = useRoute();
  const list = useQuery(async signal => {
    const items: S['KBView'][] = [];
    let offset = 0;
    for (;;) {
      const page = dataOf(await api.GET('/api/v1/knowledge-bases', {
        signal, params: { query: { offset, limit: 100 } },
      }));
      items.push(...page.items);
      offset += page.items.length;
      if (offset >= page.total || !page.items.length) return items;
    }
  }, [], true);
  const kb = list.data?.find(item => item.id === route.kb);
  return { list, kb };
}

export function KnowledgeBaseSelector({ children }: {
  children: (kb: string, maintain: boolean, detail: S['KBView']) => ReactNode;
}) {
  const { list, kb } = useKnowledgeBases();
  return <>
    <Space wrap className="file-filters">
      <Select aria-label={l.selectKB} placeholder={l.selectKB} style={{ width: 270 }}
        value={kb?.id} loading={list.loading} options={list.data?.map(item => ({ value: item.id, label: item.name }))}
        onChange={id => navigate({ kb: id, conversation: undefined, page: undefined, versionPage: undefined, chunkPage: undefined,
          sourceVersion: undefined, sourceChunk: undefined })} />
      <Button onClick={list.refresh}>{l.refreshKB}</Button>
      {list.data?.length === 0 && <Typography.Text type="secondary">{l.noKB}</Typography.Text>}
    </Space>
    <ErrorNotice error={list.error} />
    {kb && children(kb.id, kb.capabilities?.includes('knowledge.maintain') ?? false, kb)}
  </>;
}
