import { useState } from 'react';
import { Button, Drawer, Form, Input, InputNumber, Radio, Select, Slider, Space, Switch, Typography } from 'antd';
import { ApartmentOutlined, ClusterOutlined, FileSearchOutlined, SlidersOutlined, SortAscendingOutlined } from '@ant-design/icons';
import { navigate, useRoute } from '../../app/route';
import { api, dataOf } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { messages as t } from '../../shared/messages';
import { ErrorNotice, QueryNotice, useAction, useQuery } from '../../shared/requests';
import { useRetrievalProfiles } from './RetrievalProfiles';
import { labels as l } from './labels';

type KB = components['schemas']['KBView'];

export function BasicFields() {
  return <>
    <Form.Item name="name" label={t.name} rules={[{ required: true, whitespace: true, max: 200 }]}><Input /></Form.Item>
    <Form.Item name="description" label={t.description} rules={[{ max: 10000 }]}><Input.TextArea rows={2} /></Form.Item>
  </>;
}

export function IndexFields({ kb, locked = false, settingsLink }: { kb?: string; locked?: boolean; settingsLink?: React.ReactNode }) {
  const options = useQuery(async signal => dataOf(await api.GET('/api/v1/knowledge-model-options', {
    signal, params: { query: { kb_id: kb } },
  })), [kb]);
  const form = Form.useFormInstance();
  const mode = Form.useWatch(['retrieval_defaults', 'mode']);
  const threshold = Form.useWatch(['retrieval_defaults', 'score_threshold']);
  const rerank = Form.useWatch(['retrieval_defaults', 'rerank']);
  function modelSelect(purpose: 'embedding' | 'rerank') {
    const models = options.data?.filter(row => row.purpose === purpose) ?? [];
    const current = models.find(row => row.is_default);
    return <Form.Item name={purpose + '_model_id'} label={l.modelTypes[purpose]}
      getValueProps={value => ({ value: value ?? '' })} getValueFromEvent={value => value || null}
      extra={purpose === 'embedding' ? settingsLink ?? l.embeddingChangeHint : undefined}>
      <Select loading={options.loading} disabled={locked || !options.data} options={[
        { value: '', label: current ? l.workspaceModel + ' · ' + current.model : l.workspaceModel },
        ...models.map(row => ({ value: row.id, label: row.model + ' · ' + row.revision })),
      ]} />
    </Form.Item>;
  }
  const topK = Form.useWatch(['retrieval_defaults', 'limit']);
  const semanticWeight = Form.useWatch(['retrieval_defaults', 'semantic_weight']);
  const ranking = <>
    {mode === 'hybrid' ? <Form.Item name={['retrieval_defaults', 'rerank']} label="排序方式">
      <Radio.Group className="ranking-method">
        <Radio value={false}><SlidersOutlined /><strong>权重设置</strong><small>分配语义匹配与关键词匹配的比重。</small></Radio>
        <Radio value={true}><SortAscendingOutlined /><strong>重排模型</strong><small>用模型重新评估候选分块的相关性。</small></Radio>
      </Radio.Group>
    </Form.Item> : <Form.Item name={['retrieval_defaults', 'rerank']} valuePropName="checked" label={l.enableRerank}><Switch /></Form.Item>}
    {rerank && modelSelect('rerank')}
    {mode === 'hybrid' && !rerank && <Form.Item label={`语义权重 ${semanticWeight ?? 0.5} · 关键词权重 ${Number((1 - (semanticWeight ?? 0.5)).toFixed(2))}`} name={['retrieval_defaults','semantic_weight']}>
      <Slider defaultValue={0.5} min={0} max={1} step={0.05} marks={{0:'关键词', 1:'语义'}} />
    </Form.Item>}
    <div className="retrieval-limits"><div>
      <Form.Item name={['retrieval_defaults', 'limit']} label={l.retrievalLimit} rules={[{required:true}]}>
        <InputNumber min={1} max={20} precision={0} />
      </Form.Item>
      <Slider aria-label="调节 Top K" min={1} max={20} value={topK} className="limit-slider"
        onChange={value => form.setFieldValue(['retrieval_defaults','limit'],value)} />
      </div><div><Form.Item className="score-enable" label="按分数过滤"><Switch aria-label="启用 Score 阈值" checked={threshold != null}
        onChange={enabled => form.setFieldValue(['retrieval_defaults','score_threshold'], enabled ? 0.5 : null)} /></Form.Item>
      <Form.Item label="Score 阈值" name={['retrieval_defaults','score_threshold']}>
        <InputNumber min={0} max={1} step={0.05} disabled={locked || threshold == null} />
      </Form.Item>
      <Slider aria-label="调节 Score 阈值" min={0} max={1} step={0.05} value={threshold ?? 0.5}
        disabled={locked || threshold == null} className="limit-slider"
        onChange={value => form.setFieldValue(['retrieval_defaults','score_threshold'],value)} />
      </div></div><details className="retrieval-advanced"><summary>更多检索参数</summary>
      <Form.Item name={['retrieval_defaults', 'max_rounds']} label={l.maxRounds} rules={[{required:true}]}>
        <InputNumber min={1} max={2} precision={0} />
      </Form.Item>
    </details>
  </>;
  return <>
    <ErrorNotice error={options.error} />
    <section className="kb-setting"><h3>索引方式</h3><div className="index-options">
      <div><ClusterOutlined /><span><strong>高质量索引</strong><small>对文档构建向量和关键词索引。</small></span></div>
      {!locked && <div aria-disabled="true"><FileSearchOutlined /><span><strong>经济索引</strong><small>当前仅提供高质量索引。</small></span></div>}
    </div></section>
    <section className="kb-setting"><h3>Embedding 模型</h3><div>{modelSelect('embedding')}</div></section>
    <section className="kb-setting"><h3>检索设置</h3><div className="retrieval-cards">
      <Form.Item hidden name={['retrieval_defaults', 'mode']}><Input /></Form.Item>
      {(['dense','keyword','hybrid'] as const).map(value => <section key={value} className={value === mode ? 'selected' : ''}>
        <Radio name="retrieval-mode" checked={mode === value}
          onChange={() => form.setFieldValue(['retrieval_defaults','mode'], value)}>
          <span className="choice-caption">{{dense:<ClusterOutlined />,keyword:<FileSearchOutlined />,hybrid:<ApartmentOutlined />}[value]}<span><strong>{{dense:'向量检索',keyword:'全文检索',hybrid:'混合检索'}[value]}</strong>
          <small>{{dense:'按向量相似度查找语义相关的分块。',keyword:'按查询词匹配文档中的分块。',hybrid:'合并向量和关键词召回结果。'}[value]}</small></span></span>
        </Radio>
        {value === mode && <div className="ranking-controls">{ranking}</div>}
      </section>)}
    </div></section>
  </>;
}

export function SettingsForm({ kb, onClose, onSaved }: { kb: KB; onClose: () => void; onSaved?: () => void }) {
  const profiles = useRetrievalProfiles(kb.id);
  const latest = profiles.data?.items[0];
  const action = useAction();
  return <>
    <QueryNotice loading={profiles.loading} error={profiles.error} />
    <ErrorNotice error={action.error} />
    {profiles.data && <Form layout="vertical" disabled={action.busy} initialValues={{ ...kb, retrieval_defaults: {
      mode: latest?.mode ?? 'keyword', limit: latest?.limit ?? 5,
      semantic_weight: latest?.semantic_weight ?? undefined, score_threshold: latest?.score_threshold ?? null,
      max_rounds: latest?.max_rounds ?? 1, rerank: latest?.rerank ?? false,
    } }} onFinish={(body: components['schemas']['KBUpdate']) => void action.run(async signal => {
      await api.PATCH('/api/v1/knowledge-bases/{kb_id}', { signal, params: { path: { kb_id: kb.id } },
        body: { ...body, expected_profile_id: latest?.id ?? null } });
      onSaved?.(); onClose();
    })}>
      <section className="kb-setting"><h3>基本信息</h3><div><BasicFields /></div></section>
      <IndexFields kb={kb.id} />
      <Space className="settings-actions"><Button type="primary" htmlType="submit" loading={action.busy}>{t.submit}</Button>
        <Button onClick={onClose}>{t.cancel}</Button></Space>
    </Form>}
  </>;
}

export function KnowledgeSettingsPage({ kb, onClose, onSaved }: { kb: KB; onClose: () => void; onSaved?: () => void }) {
  return <section className="library-settings-page" aria-label="知识库设置">
    <Typography.Text type="secondary">{kb.name}</Typography.Text><h1>知识库设置</h1>
    <SettingsForm key={kb.id} kb={kb} onClose={onClose} onSaved={onSaved} />
  </section>;
}

export function EditKnowledgeBase({ kb, onSaved, inline = false, link = false }: { kb: KB; onSaved?: () => void; inline?: boolean; link?: boolean }) {
  const [open, setOpen] = useState(false);
  const { view } = useRoute();
  if (!inline) return <Button type={link ? 'link' : 'default'} disabled={link ? false : undefined} onClick={() => navigate({view:view === 'files' ? 'files' : 'knowledge', kb:kb.id, settings:1})}>知识库设置</Button>;
  return <>
    <Button onClick={() => setOpen(true)}>知识库设置</Button>
    <Drawer open={open} width="min(960px, 100vw)" destroyOnHidden
      title={<><Typography.Text type="secondary">{kb.name}</Typography.Text><h2>知识库设置</h2></>}
      onClose={() => setOpen(false)}>
      {open && <SettingsForm kb={kb} onClose={() => setOpen(false)} onSaved={onSaved} />}
    </Drawer>
  </>;
}
