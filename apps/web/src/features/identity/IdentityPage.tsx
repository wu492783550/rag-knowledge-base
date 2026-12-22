import { listUsers } from './subjects';
﻿import { Button, Card, Form, Input, Select, Space, Table } from 'antd';
import type { components } from '../../api/generated/schema';
import { api, dataOf } from '../../api/client';
import { ErrorNotice, QueryNotice, useAction, useQuery } from '../../shared/requests';
import { messages as t } from '../../shared/messages';
import { navigate, useRoute } from '../../app/route';
type Schemas = components['schemas'];
export default function IdentityPage({ view, user }: { view: 'users' | 'groups'; user: Schemas['UserView'] }) {
  const { page } = useRoute();
  const action = useAction();
  const [form] = Form.useForm();
  const users = useQuery(async signal => view === 'groups' && user.capabilities.includes('users.manage')
    ? listUsers(signal) : [], [user.id, view]);
  const query = useQuery(async signal => view === 'users'
    ? dataOf(await api.GET('/api/v1/users', { params: { query: { offset: (page - 1) * 20, limit: 20 } }, signal }))
    : dataOf(await api.GET('/api/v1/groups', { params: { query: { offset: (page - 1) * 20, limit: 20 } }, signal })), [view, page]);
  return <Space direction="vertical" size="large" className="full-width">
    <ErrorNotice error={action.error} />
    <Card title={view === 'users' ? t.createUser : t.createGroup}>
      {view === 'users' ? <Form form={form} layout="vertical" onFinish={(body: Schemas['UserInput']) => void action.run(async signal => {
        await api.POST('/api/v1/users', { body, signal }); form.resetFields(); query.refresh(); users.refresh();
      })} initialValues={{ role: 'member' }}>
        <Form.Item name="username" label={t.username} rules={[{ required: true, whitespace: true, max: 100 }]}><Input autoComplete="off" /></Form.Item>
        <Form.Item name="password" label={t.password} rules={[{ required: true, min: 12, max: 1024 }]}><Input.Password autoComplete="new-password" /></Form.Item>
        <Form.Item name="role" label={t.role} rules={[{ required: true }]}><Select options={[
          { value: 'admin', label: t.adminRole }, { value: 'maintainer', label: t.maintainerRole }, { value: 'member', label: t.memberRole }, { value: 'evaluator', label: t.evaluatorRole },
        ]} /></Form.Item><Button type="primary" htmlType="submit" loading={action.busy}>{t.createUser}</Button>
      </Form> : <Form form={form} layout="vertical" onFinish={(body: Schemas['GroupInput']) => void action.run(async signal => {
        await api.POST('/api/v1/groups', { body, signal }); form.resetFields(); query.refresh();
      })}><Form.Item name="name" label={t.name} rules={[{ required: true, whitespace: true, max: 200 }]}><Input /></Form.Item>
        <Button type="primary" htmlType="submit" loading={action.busy}>{t.createGroup}</Button></Form>}
    </Card>
    <Card title={view === 'users' ? t.users : t.groups} extra={<Button onClick={() => { query.refresh(); users.refresh(); }}>{t.refresh}</Button>}>
      <QueryNotice loading={users.loading} error={users.error} />
      <QueryNotice loading={query.loading} error={query.error} empty={query.data?.items.length === 0} />
      {query.data && <Table<Schemas["UserView"] | Schemas["GroupView"]> rowKey="id" dataSource={query.data.items} columns={[
        { title: t.name, render: (_, row) => 'username' in row ? row.username : row.name },
        { title: 'ID', dataIndex: 'id' },
        { title: view === 'users' ? t.role : t.members, render: (_, row) => 'role' in row ? row.role : <Members group={row} users={users.data ?? []} onSaved={query.refresh} /> },
      ]} pagination={{ current: page, pageSize: 20, total: query.data.total, onChange: p => navigate({ page: p }) }} />}
    </Card>
  </Space>;
}
function Members({ group, users, onSaved }: { group: Schemas['GroupView']; users: Schemas['UserView'][]; onSaved: () => void }) {
  const action = useAction();
  return <Form key={group.member_ids.join(',')} initialValues={{ member_ids: group.member_ids }} onFinish={(body: Schemas['MembersInput']) => void action.run(async signal => {
    await api.PUT('/api/v1/groups/{group_id}/members', { signal, params: { path: { group_id: group.id } }, body: { ...body, revision: group.revision } }); onSaved();
  })}>
    <Form.Item name="member_ids"><Select aria-label={t.members} mode="tags" optionFilterProp="label" style={{ minWidth: 230 }} options={users.map(u => ({ value: u.id, label: u.username }))} /></Form.Item>
    <ErrorNotice error={action.error} /><Button htmlType="submit" loading={action.busy}>{t.saveMembers}</Button>
  </Form>;
}



