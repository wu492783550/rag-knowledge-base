import { useState } from 'react';
import { Button, Card, Checkbox, Col, Drawer, Form, Input, InputNumber, Row, Segmented, Select, Space, Tabs, Table, Tag, Typography } from 'antd';
import { api, dataOf } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { messages as t } from '../../shared/messages';
import { ErrorNotice, QueryNotice, useAction, useQuery } from '../../shared/requests';
import { labels as l } from './labels';

type Input = components['schemas']['ModelInput'];
type Model = components['schemas']['ModelView'];
type ModelRow = Model & { children?: ModelRow[]; additionalConfiguration?: true };
type Purpose = Input['purpose'];

const purposeNames = l.modelTypes;
const purposes = (['generation', 'embedding', 'rerank'] as const)
  .map(value => ({ value, label: purposeNames[value] }));
const providers = {
  ollama: 'Ollama', custom: '自定义', dashscope: '阿里百炼', siliconflow: '硅基流动', openai_compatible: 'OpenAI 兼容服务',
};
const providerOptions = Object.entries(providers).map(([value, label]) => ({ value, label }));
const authOptions = [{ value: 'none', label: '无鉴权' }, { value: 'bearer', label: 'Bearer API Key' }];
const unspecifiedRevision = '未指定';

export default function ModelConfigPage() {
  const [filter, setFilter] = useState<Purpose | 'all'>('all');
  const [section, setSection] = useState('list');
  const [testId, setTestId] = useState<string>();
  const [showHistory, setShowHistory] = useState(false);
  const [editor, setEditor] = useState<{ model?: Model }>();
  const [testing, setTesting] = useState<string>();
  const [verified, setVerified] = useState<string>();
  const testAction = useAction();
  const rows = useQuery(async signal => dataOf(await api.GET('/api/v1/model-configs', { signal })), []);
  const filtered = rows.data?.filter(row => filter === 'all' || row.purpose === filter);
  const latest = filtered?.filter(row => row.is_current);
  const visible = showHistory ? filtered : latest;
  const serviceGroups = new Map<string, Model[]>();
  for (const row of visible ?? []) {
    const key = JSON.stringify([row.purpose, row.endpoint]);
    const models = serviceGroups.get(key);
    if (models) models.push(row);
    else serviceGroups.set(key, [row]);
  }
  const serviceRows: ModelRow[] = Array.from(serviceGroups.values(), models => {
    const representative = models.find(model => model.is_default) ?? models[0];
    const children = models.filter(model => model.id !== representative.id)
      .map(model => ({ ...model, additionalConfiguration: true as const }));
    return { ...representative, children: children.length ? children : undefined };
  });
  const modelByName = new Map(visible?.map(row => [row.model, row.model]));
  const sharedNames = new Set<string>();
  for (const row of visible ?? []) {
    const namedModel = modelByName.get(row.display_name);
    if (namedModel !== undefined && namedModel !== row.model) sharedNames.add(row.display_name);
    modelByName.set(row.display_name, row.model);
  }
  const testConnection = (row: Model) => void testAction.run(async signal => {
    setTesting(row.id);
    setVerified(undefined);
    try {
      await api.POST('/api/v1/model-configs/{profile_id}/test', { signal, params: { path: { profile_id: row.id } } });
      setVerified(row.id);
    } finally {
      setTesting(undefined);
    }
  });

  return <>
    <Typography.Title level={2}>模型提供商</Typography.Title>
    <Tabs activeKey={section} onChange={setSection} items={[{ key: 'list', label: '模型列表' }, { key: 'test', label: '模型测试' }]} />
    {section === 'test' ? <Card title="模型连接测试">
      <QueryNotice loading={rows.loading} error={rows.error} empty={rows.data?.length === 0} />
      <Space wrap><Select aria-label="待测试模型" placeholder="选择模型" value={testId} onChange={setTestId}
        disabled={testAction.busy} style={{ minWidth: 245 }} options={rows.data?.filter(row => row.is_current).map(row => ({ value: row.id, label: purposeNames[row.purpose] + ' · ' + row.model }))} />
        <Button type="primary" disabled={!testId} loading={testAction.busy} onClick={() => {
          const row = rows.data?.find(item => item.id === testId); if (row) testConnection(row);
        }}>{l.testConnection}</Button>
        {testId && verified === testId && <Typography.Text type="success" role="status">{l.connectionPassed}</Typography.Text>}
      </Space><ErrorNotice error={testAction.error} />
    </Card> :
    <Card>
      <Space wrap className="file-filters">
        <Button type="primary" onClick={() => setEditor({})}>{l.addModel}</Button>
        <Segmented<Purpose | 'all'> aria-label={l.modelFilter} value={filter} onChange={setFilter}
          options={[{ value: 'all', label: '全部' }, ...purposes]} />
        {filtered && latest && filtered.length > latest.length &&
          <Checkbox checked={showHistory} onChange={event => setShowHistory(event.target.checked)}>{l.showModelHistory}</Checkbox>}
      </Space>
      <ErrorNotice error={testAction.error} />
      <QueryNotice loading={rows.loading} error={rows.error} />
      {visible && <Table<ModelRow>
        rowKey="id"
        pagination={false} dataSource={serviceRows}
        locale={{ expand: l.expandModelService, collapse: l.collapseModelService }} columns={[
        { title: l.modelDisplayName, render: (_, row) => {
          const name = sharedNames.has(row.display_name) ? row.model : row.display_name;
          return <Space direction="vertical" size={0}>
            <Space wrap>
              <Typography.Text strong>{name}</Typography.Text>
              {row.is_default && <Tag color="blue">{l.defaultModel}</Tag>}
            </Space>
            {name !== row.model && <Typography.Text type="secondary">{row.model}</Typography.Text>}
          </Space>;
        } },
        { title: l.modelPurpose, render: (_, row) => <Tag>{purposeNames[row.purpose]}</Tag> },
        { title: l.modelProvider, render: (_, row) => providers[row.provider] },
        { title: l.revision, dataIndex: 'revision' },
        { title: l.endpoint, render: (_, row) => row.additionalConfiguration ? null
          : <Typography.Text style={{ overflowWrap: 'anywhere' }}>{row.endpoint}</Typography.Text> },
        { title: l.modelAuth, render: (_, row) => authOptions.find(option => option.value === row.auth_mode)?.label },
        { title: l.operation, render: (_, row) => <Space wrap>
          <Button disabled={!row.is_current} onClick={() => setEditor({ model: row })}>{l.editModel}</Button>
          <Button loading={testing === row.id} disabled={testAction.busy && testing !== row.id}
            onClick={() => testConnection(row)}>{l.testConnection}</Button>
          {verified === row.id && <Typography.Text type="success" role="status">{l.connectionPassed}</Typography.Text>}
        </Space> },
      ]} />}
    </Card>}
    {editor && <ModelEditor model={editor.model} onClose={() => setEditor(undefined)} onSaved={model => {
      setEditor(undefined);
      setFilter(model.purpose);
      setVerified(undefined);
      rows.refresh();
    }} />}
  </>;
}

function ModelEditor({ model, onClose, onSaved }: { model?: Model; onClose: () => void; onSaved: (model: Model) => void }) {
  const [form] = Form.useForm<Input & { context_window?: number }>();
  const action = useAction();
  const purpose = Form.useWatch('purpose', form) ?? model?.purpose ?? 'generation';
  const provider = Form.useWatch('provider', form) ?? model?.provider;
  const authMode = Form.useWatch('auth_mode', form) ?? model?.auth_mode ?? 'none';
  const endpoint = Form.useWatch('endpoint', form) ?? model?.endpoint ?? '';
  const keepKey = model?.has_api_key && endpoint.trim().replace(/\/+$/, '') === model.endpoint;
  const requiresKey = authMode === 'bearer' && !keepKey;
  const initialValues = {
    purpose: 'generation', provider: 'custom', auth_mode: 'none', timeout_seconds: 15,
    max_tokens: 4096, generation_max_tokens: 512, ...model,
    revision: model?.revision === unspecifiedRevision ? '' : model?.revision,
    context_window: model?.purpose === 'generation' ? model.max_tokens ?? undefined : undefined,
  };

  return <Drawer open title={model ? l.editModel : l.addModel} width="min(640px, 100vw)"
    closable={!action.busy} maskClosable={!action.busy} keyboard={!action.busy} onClose={onClose}
    footer={<Space style={{ justifyContent: 'flex-end', width: '100%' }}>
      <Button disabled={action.busy} onClick={onClose}>{t.cancel}</Button>
      <Button type="primary" onClick={() => form.submit()} loading={action.busy}>{l.saveModel}</Button>
    </Space>}>
    <ErrorNotice error={action.error} />
    <Typography.Paragraph type="secondary">{l.modelDefaultHint}</Typography.Paragraph>
    <Form form={form} initialValues={initialValues} layout="vertical" disabled={action.busy}
      onFinish={values => void action.run(async signal => {
        const body: Input = {
          purpose: model?.purpose ?? values.purpose,
          source_config_id: model?.id,
          make_default: values.make_default,
          display_name: values.display_name?.trim(),
          provider: values.provider,
          endpoint: values.endpoint.trim(),
          model: values.model.trim(),
          revision: values.revision?.trim() || unspecifiedRevision,
          timeout_seconds: values.timeout_seconds,
          auth_mode: values.auth_mode,
          api_key: values.auth_mode === 'bearer' ? values.api_key?.trim() || undefined : undefined,
          ...(values.purpose === 'embedding' && { dimensions: values.dimensions, max_tokens: values.max_tokens }),
          ...(values.purpose === 'generation' && {
            generation_max_tokens: values.generation_max_tokens, max_tokens: values.context_window,
          }),
        };
        const saved = dataOf(await api.POST('/api/v1/model-configs', { signal, body }));
        onSaved(saved);
      })}>
      <Row gutter={16}>
        <Col xs={24} sm={12}>
          <Form.Item name="purpose" label={l.modelPurpose}>
            <Select disabled={Boolean(model) || action.busy} options={purposes} />
          </Form.Item>
        </Col>
        <Col xs={24} sm={12}>
          <Form.Item name="provider" label={l.modelProvider}><Select options={providerOptions} /></Form.Item>
        </Col>
      </Row>
      {!model?.is_default && <Form.Item name="make_default" valuePropName="checked">
        <Checkbox>{l.makeDefault}</Checkbox>
      </Form.Item>}
      <Form.Item name="display_name" label={l.modelDisplayName}><Input maxLength={255} /></Form.Item>
      <Card size="small" title={l.modelConnection} style={{ marginBottom: 20 }}>
        <Form.Item name="endpoint" label={l.baseURL} extra={provider === 'ollama' ? l.ollamaURLHint : purpose === 'rerank' ? l.rerankURLHint : l.baseURLHint}
          rules={[{ required: true }]}>
          <Input placeholder="https://provider.example/v1" maxLength={500} />
        </Form.Item>
        <Row gutter={16}>
          <Col xs={24} sm={14}>
            <Form.Item name="auth_mode" label={l.modelAuth}><Select options={authOptions} /></Form.Item>
          </Col>
          <Col xs={24} sm={10}>
            <Form.Item name="timeout_seconds" label={l.modelTimeout} rules={[{ required: true }]}>
              <InputNumber min={1} max={300} precision={0} className="full-width" />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="api_key" label={requiresKey ? l.apiKey : l.optionalModelKey}
          extra={authMode === 'none' ? l.optionalModelKeyHint : keepKey ? l.keepModelKey : undefined}
          dependencies={['auth_mode', 'endpoint']}
          rules={requiresKey ? [{ required: true, whitespace: true, message: l.requiredModelKey }] : []}>
          <Input.Password autoComplete="new-password" disabled={authMode === 'none'} />
        </Form.Item>
      </Card>
      <Card size="small" title={l.modelParameters}>
        <Form.Item name="model" label={l.interfaceModel} rules={[{ required: true, whitespace: true }]}>
          <Input maxLength={255} />
        </Form.Item>
        <Form.Item name="revision" label={l.optionalModelRevision} extra={l.modelRevisionHint}>
          <Input maxLength={100} />
        </Form.Item>
        {purpose === 'embedding' && <Row gutter={16}>
          <Col xs={24} sm={12}>
            <Form.Item name="dimensions" label={l.dimensions} rules={[{ required: true }]}>
              <InputNumber min={1} max={65536} precision={0} className="full-width" />
            </Form.Item>
          </Col>
          <Col xs={24} sm={12}>
            <Form.Item name="max_tokens" label={l.max_tokens} rules={[{ required: true }]}>
              <InputNumber min={1} precision={0} className="full-width" />
            </Form.Item>
          </Col>
        </Row>}
        {purpose === 'generation' && <>
          <Form.Item name="context_window" label={l.generationContextWindow} extra={l.generationContextHint}>
            <InputNumber min={1} precision={0} className="full-width" />
          </Form.Item>
          <Form.Item name="generation_max_tokens" label={l.maxGenerationTokens} rules={[{ required: true }]}>
            <InputNumber min={1} max={131072} precision={0} className="full-width" />
          </Form.Item>
        </>}
      </Card>
    </Form>
  </Drawer>;
}
