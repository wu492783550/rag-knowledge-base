import { Button, Checkbox, Collapse, Form, Input, Select, Space } from 'antd';
import type { components } from '../../api/generated/schema';
import { api, dataOf } from '../../api/client';
import { messages as t } from '../../shared/messages';
import { ErrorNotice, useAction, useQuery } from '../../shared/requests';
import { labels as l } from './labels';

type Grants = components['schemas']['DocumentGrantsInput'];

export function DocumentGrantsPanel({ document }: { document: string }) {
  return <Collapse items={[{ key: 'permissions', label: l.documentGrants,
    children: <DocumentGrantsForm document={document} /> }]} />;
}

function DocumentGrantsForm({ document }: { document: string }) {
  const action = useAction();
  const query = useQuery(async signal => dataOf(await api.GET('/api/v1/documents/{document_id}/grants', {
    signal, params: { path: { document_id: document } },
  })), [document]);
  return <>
    <p>{l.restrictionHint}</p><Button onClick={query.refresh}>{t.refresh}</Button>
    <ErrorNotice error={query.error ?? action.error} />
    {query.data && <Form<Grants> initialValues={query.data} layout="vertical" onFinish={values => void action.run(async signal => {
      await api.PUT('/api/v1/documents/{document_id}/grants', {
        signal, params: { path: { document_id: document } },
        body: { revision: query.data!.revision, restricted: values.restricted,
          grants: values.grants.map(grant => ({ ...grant, access: 'read' as const })) },
      });
      query.refresh();
    })}>
      <Form.Item name="restricted" valuePropName="checked"><Checkbox>{l.restrictDocument}</Checkbox></Form.Item>
      <Form.List name="grants">{(fields, { add, remove }) => <>
        {fields.map(field => <Space key={field.key} wrap align="baseline">
          <Form.Item name={[field.name, 'subject_type']} label={t.subject} rules={[{ required: true }]}>
            <Select style={{ width: 115 }} options={[{ value: 'user', label: t.user }, { value: 'group', label: t.group }]} />
          </Form.Item>
          <Form.Item name={[field.name, 'subject_id']} label={t.subjectId} rules={[{ required: true }]}>
            <Input placeholder={t.subjectPlaceholder} />
          </Form.Item>
          <Button danger onClick={() => remove(field.name)}>{t.delete}</Button>
        </Space>)}
        <Button onClick={() => add({ subject_type: 'user', access: 'read' })}>{t.addGrant}</Button>
      </>}</Form.List>
      <Button type="primary" htmlType="submit" loading={action.busy}>{t.saveGrants}</Button>
    </Form>}
  </>;
}
