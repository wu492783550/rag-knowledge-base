import { Button, Card, Col, Form, Input, InputNumber, Row, Select, Space, Table, Tag, Typography } from 'antd';
import type { TableColumnsType } from 'antd';
import { api, dataOf } from '../../api/client';
import type { components, operations } from '../../api/generated/schema';
import { navigate, useRoute } from '../../app/route';
import { labels as retrievalLabels } from '../knowledge/labels';
import { RetrievalResult } from '../knowledge/RetrievalProfiles';
import { messages } from '../../shared/messages';
import { QueryNotice, useQuery } from '../../shared/requests';

type Log = components['schemas']['RequestLogView'];
type Query = NonNullable<operations['listRequestLogs']['parameters']['query']>;
type Filters = Pick<ReturnType<typeof useRoute>,
  'logTrace' | 'logRoute' | 'logMethod' | 'logUser' | 'logFrom' | 'logTo'> & { logStatus?: number };
const methods: Log['method'][] = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS', 'TRACE', 'CONNECT', 'OTHER'];
const pageSize = 20;
const t = messages.requestLogs;
const timeFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'short', timeStyle: 'medium' });

function RetrievalDetails({ value }: { value: NonNullable<Log['retrieval']> }) {
  const l = retrievalLabels;
  return <div>
    <RetrievalResult value={value} />
    {value.profile_id && <Typography.Text copyable={{ text: value.profile_id }}>
      {l.retrievalProfile} v{value.revision} · {value.profile_id}
    </Typography.Text>}
    <ul>
      {value.execution.map(round => <li key={round.number}>
        {l.rounds} {round.number} · {l.keyword} {round.keyword === 'applied' ? '已执行' : '未执行'}
        {' · '}{l.dense} {{ applied: '已执行', skipped: '未执行', unavailable: '不可用' }[round.dense]}
        {' · '}{round.fusion ? '已融合' : '未融合'}{' · '}{l.rerankState[round.rerank_status]}
      </li>)}
    </ul>
  </div>;
}

function localTime(timestamp: string) {
  const date = new Date(timestamp);
  if (!Number.isFinite(date.getTime())) return '';
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function isoTime(value?: string) {
  return value ? new Date(value).toISOString() : undefined;
}

const columns: TableColumnsType<Log> = [
  { title: t.startedAt, dataIndex: 'started_at', width: 160, render: value => timeFormat.format(new Date(value)) },
  { title: t.method, dataIndex: 'method', width: 110 },
  { title: t.route, dataIndex: 'route', render: value => <Typography.Text code>
    {value === '(unmatched)' ? t.unmatched : value}
  </Typography.Text> },
  { title: t.status, dataIndex: 'status_code', width: 96, render: value =>
    <Tag color={value >= 500 ? 'error' : value >= 400 ? 'warning' : value >= 300 ? 'blue' : 'success'}>{value}</Tag> },
  { title: t.duration, dataIndex: 'duration_ms', width: 105, align: 'right', render: value => `${value} ms` },
  { title: t.userId, dataIndex: 'user_id', width: 178, render: (value: string | null) =>
    value ? <Typography.Text copyable={{ text: value }} title={value}>{value.slice(0, 8)}…</Typography.Text> : t.anonymous },
  { title: t.errorCode, dataIndex: 'error_code', width: 155, render: value => value ?? '—' },
  { title: t.traceId, dataIndex: 'trace_id', width: 190, render: (value: string) =>
    <Typography.Text copyable={{ text: value }} title={value}>{value.slice(0, 12)}…</Typography.Text> },
];

function LogFilters({ initial, refresh }: { initial: Filters; refresh: () => void }) {
  const [form] = Form.useForm<Filters>();
  return <Form form={form} layout="vertical" initialValues={initial} onFinish={(values: Filters) => {
    navigate({
      logTrace: values.logTrace?.trim().toLowerCase() || undefined,
      logRoute: values.logRoute?.trim() || undefined,
      logUser: values.logUser?.trim() || undefined,
      logMethod: values.logMethod || undefined,
      logStatus: values.logStatus ?? undefined,
      logFrom: isoTime(values.logFrom),
      logTo: isoTime(values.logTo),
      logPage: undefined,
    });
    refresh();
  }}>
    <Row gutter={[16, 0]}>
      <Col xs={24} md={12} xl={8}><Form.Item name="logTrace" label={t.traceId}
        rules={[{ pattern: /^[0-9a-f]{32}$/i, message: t.invalidTrace, transform: value => value?.trim() }]}>
        <Input allowClear maxLength={32} />
      </Form.Item></Col>
      <Col xs={24} md={12} xl={8}><Form.Item name="logRoute" label={t.route}>
        <Input allowClear maxLength={255} />
      </Form.Item></Col>
      <Col xs={24} md={12} xl={8}><Form.Item name="logUser" label={t.userId}>
        <Input allowClear maxLength={36} />
      </Form.Item></Col>
      <Col xs={12} md={6} xl={4}><Form.Item name="logMethod" label={t.method}>
        <Select allowClear options={methods.map(method => ({ value: method }))} />
      </Form.Item></Col>
      <Col xs={12} md={6} xl={4}><Form.Item name="logStatus" label={t.status}>
        <InputNumber className="full-width" min={100} max={599} precision={0} />
      </Form.Item></Col>
      <Col xs={24} md={12} xl={8}><Form.Item name="logFrom" label={t.from}>
        <Input type="datetime-local" />
      </Form.Item></Col>
      <Col xs={24} md={12} xl={8}><Form.Item name="logTo" label={t.to} dependencies={['logFrom']}
        rules={[({ getFieldValue }) => ({
          validator(_, value) {
            const start = getFieldValue('logFrom');
            return start && value && value < start ? Promise.reject(new Error(t.invalidRange)) : Promise.resolve();
          },
        })]}>
        <Input type="datetime-local" />
      </Form.Item></Col>
    </Row>
    <Space wrap>
      <Button type="primary" htmlType="submit">{t.search}</Button>
      <Button onClick={() => {
        form.resetFields();
        navigate({ logTrace: undefined, logRoute: undefined, logUser: undefined, logMethod: undefined,
          logStatus: undefined, logFrom: undefined, logTo: undefined, logPage: undefined });
      }}>{t.reset}</Button>
      <Button onClick={refresh}>{messages.refresh}</Button>
    </Space>
  </Form>;
}

export default function RequestLogsPage() {
  const { logTrace, logRoute, logUser, logMethod, logStatus, logFrom, logTo, logPage } = useRoute();
  const method = methods.find(value => value === logMethod);
  const status = /^\d{3}$/.test(logStatus) ? Number(logStatus) : undefined;
  const queryArgs: Query = {
    trace_id: logTrace || undefined, route: logRoute || undefined, user_id: logUser || undefined,
    method, status_code: status, started_from: logFrom || undefined, started_to: logTo || undefined,
    offset: (logPage - 1) * pageSize, limit: pageSize,
  };
  const query = useQuery(async signal => dataOf(await api.GET('/api/v1/request-logs', {
    params: { query: queryArgs }, signal,
  })), [logTrace, logRoute, logUser, method, status, logFrom, logTo, logPage]);

  return <Card title={t.title}>
    <LogFilters key={JSON.stringify([logTrace, logRoute, logUser, method, status, logFrom, logTo])}
      initial={{ logTrace, logRoute, logUser, logMethod: method ?? '', logStatus: status,
        logFrom: localTime(logFrom), logTo: localTime(logTo) }} refresh={query.refresh} />
    <QueryNotice loading={query.loading} error={query.error} />
    {query.data && <Table<Log> className="request-log-table" columns={columns} rowKey="trace_id"
      dataSource={query.data.items} locale={{ emptyText: t.empty }} scroll={{ x: 1140 }}
      expandable={{ rowExpandable: row => row.retrieval != null,
        expandedRowRender: row => row.retrieval && <RetrievalDetails value={row.retrieval} /> }}
      pagination={{ total: query.data.total, current: logPage, pageSize, showSizeChanger: false,
        showTotal: total => `${total} ${t.total}`,
        onChange: page => navigate({ logPage: page === 1 ? undefined : page }) }} />}
  </Card>;
}
