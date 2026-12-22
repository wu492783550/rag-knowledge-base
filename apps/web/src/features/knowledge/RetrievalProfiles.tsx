import { useState } from 'react';
import { Button, Checkbox, Form, Input, InputNumber, Modal, Select, Space, Typography } from 'antd';
import type { paths } from '../../api/generated/schema';
import { api, dataOf } from '../../api/client';
import { messages as t } from '../../shared/messages';
import { ErrorNotice, QueryNotice, useAction, useQuery } from '../../shared/requests';
import { labels as l } from './labels';

const path = '/api/v1/knowledge-bases/{kb_id}/retrieval-profiles';
type ProfileInput = paths[typeof path]['post']['requestBody']['content']['application/json'];
export const modeOptions = (['keyword', 'dense', 'hybrid'] as const).map(value => ({ value, label: l[value] }));

export function useRetrievalProfiles(kb: string) {
  const list = useQuery(async signal => dataOf(await api.GET(path, { signal, params: { path: { kb_id: kb } } })), [kb]);
  const [selection, select] = useState<string>();
  const profileId = selection ?? list.data?.items[0]?.id ?? '';
  return { ...list, kb, profileId, select };
}

type ProfileSelection = ReturnType<typeof useRetrievalProfiles>;
export function RetrievalProfiles({ profiles, temporaryOption, mode, rerank, disabled }: {
  profiles: ProfileSelection; temporaryOption?: boolean; mode: ProfileInput['mode']; rerank: boolean; disabled?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const selected = profiles.data?.items.find(item => item.id === profiles.profileId);
  return <>
    <QueryNotice loading={profiles.loading} error={profiles.error} />
    {profiles.error != null && <Button onClick={profiles.refresh}>{t.refresh}</Button>}
    {profiles.data && <Space wrap className="file-filters">
      <label htmlFor="retrieval-profile">{l.retrievalProfile}</label>
      <Select id="retrieval-profile" style={{ minWidth: 180 }} disabled={disabled} value={profiles.profileId}
        onChange={profiles.select} options={[{ value: '', label: l.defaultQuestion },
          ...(temporaryOption ? [{ value: 'temporary', label: l.customSearch }] : []), ...profiles.data.items.map(item =>
          ({ value: item.id, label: `${item.name} · v${item.revision}` }))]} />
      {profiles.data.can_manage && <Button disabled={disabled} onClick={() => setEditing(true)}>{l.newProfile}</Button>}
    </Space>}
    {editing && profiles.data?.can_manage && <ProfileEditor kb={profiles.kb}
      initial={{ mode: selected?.mode ?? mode, rerank: selected?.rerank ?? rerank, limit: selected?.limit ?? 5,
        context_tokens: selected?.context_tokens ?? 2048, allow_fallback: selected?.allow_fallback ?? true,
        max_rounds: selected?.max_rounds ?? 1, name: selected?.name ?? '' }}
      close={() => setEditing(false)} saved={id => {
        setEditing(false); profiles.select(id); profiles.refresh();
      }} />}
  </>;
}

function ProfileEditor({ kb, initial, close, saved }: {
  kb: string; initial: ProfileInput; close: () => void; saved: (id: string) => void;
}) {
  const action = useAction();
  const [form] = Form.useForm<ProfileInput>();
  return <Modal open title={l.newProfile} onCancel={close} okText={l.saveProfile} cancelText={t.cancel}
    confirmLoading={action.busy} onOk={() => form.submit()} closable={!action.busy} maskClosable={!action.busy}
    keyboard={!action.busy} cancelButtonProps={{ disabled: action.busy }}>
    <ErrorNotice error={action.error} />
    <Form form={form} initialValues={initial} layout="vertical" disabled={action.busy} onFinish={body => void action.run(async signal => {
      const created = dataOf(await api.POST(path, { signal, params: { path: { kb_id: kb } }, body: { ...body, name: body.name.trim() } }));
      if (!signal.aborted) saved(created.id);
    })}>
      <Form.Item label={l.profileName} name="name" rules={[{ required: true, whitespace: true }]}><Input /></Form.Item>
      <Form.Item label={l.retrievalMode} name="mode"><Select options={modeOptions} /></Form.Item>
      <Space align="start" wrap>
        <Form.Item label={l.retrievalLimit} name="limit" rules={[{ required: true, type: 'integer', min: 1, max: 20 }]}><InputNumber min={1} max={20} precision={0} /></Form.Item>
        <Form.Item label={l.contextTokens} name="context_tokens" rules={[{ required: true, type: 'integer', min: 512, max: 8192 }]}><InputNumber min={512} max={8192} precision={0} /></Form.Item>
        <Form.Item label={l.maxRounds} name="max_rounds" rules={[{ required: true, type: 'integer', min: 1, max: 2 }]}><InputNumber min={1} max={2} precision={0} /></Form.Item>
      </Space>
      <Form.Item name="rerank" valuePropName="checked"><Checkbox>{l.enableRerank}</Checkbox></Form.Item>
      <Form.Item name="allow_fallback" valuePropName="checked"><Checkbox>{l.allowFallback}</Checkbox></Form.Item>
    </Form>
  </Modal>;
}

export type RetrievalSummary = {
  mode: 'keyword' | 'dense' | 'hybrid';
  effective_mode: 'keyword' | 'dense' | 'hybrid';
  rerank_status: keyof typeof l.rerankState;
  rounds: number;
  limit?: number | null;
  max_rounds?: number | null;
  noSearchableDocuments?: boolean;
};

export function useEmptyLibrary(kb: string, check: boolean) {
  const query = useQuery(async signal => {
    if (!check) return false;
    const page = dataOf(await api.GET('/api/v1/knowledge-bases/{kb_id}/documents', {
      signal, params: { path: { kb_id: kb }, query: { offset: 0, limit: 1 } },
    }));
    return page.total === 0;
  }, [kb, check]);
  return check && query.data === true;
}

export function hasNoSearchableDocuments(execution: unknown) {
  if (!Array.isArray(execution) || execution.length !== 1) return false;
  const round: unknown = execution[0];
  return round !== null && typeof round === 'object'
    && 'keyword' in round && round.keyword === 'skipped'
    && 'dense' in round && round.dense === 'skipped';
}

export function RetrievalResult({ value }: { value?: RetrievalSummary | null }) {
  if (!value || value.noSearchableDocuments) return null;
  const effective = l[value.effective_mode];
  return <Typography.Paragraph type="secondary">
    {l.effectiveStrategy} · {effective}{value.mode !== value.effective_mode && `（${l.fallbackMode(effective)}）`}
    {' · '}{l.rerankState[value.rerank_status]}{' · '}{l.rounds} {value.rounds}
    {value.max_rounds != null && ` / ${value.max_rounds}`}
    {value.limit != null && ` · Top-K ${value.limit}`}
  </Typography.Paragraph>;
}
