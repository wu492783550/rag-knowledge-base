import { listUsers, listGroups } from '../identity/subjects';
﻿import { Button, Card, Form, Input, Select, Space } from 'antd';
import type { components } from '../../api/generated/schema';
import { api, dataOf } from '../../api/client';
import { ErrorNotice, QueryNotice, useAction, useQuery } from '../../shared/requests';
import { messages as t } from '../../shared/messages';
type Schemas = components['schemas'];
export function GrantsPanel({ kb, user, onSaved }: { kb: Schemas['KBView']; user: Schemas['UserView']; onSaved: () => void }) {
  const action = useAction();
  const grants = useQuery(async signal => dataOf(await api.GET('/api/v1/knowledge-bases/{kb_id}/grants', { params: { path: { kb_id: kb.id } }, signal })), [kb.id]);
  const subjects = useQuery(async signal => {
    const [users, groups] = await Promise.all([
      user.capabilities.includes('users.manage') ? listUsers(signal) : [],
      user.capabilities.includes('groups.manage') ? listGroups(signal) : [],
    ]);
    return { users, groups };
  }, [user.id]);
  return <Card title={t.grants} extra={<Button onClick={() => { grants.refresh(); subjects.refresh(); }}>{t.refresh}</Button>}>
    <QueryNotice loading={subjects.loading} error={subjects.error} />
    <p>{t.grantHint}</p><ErrorNotice error={action.error} /><QueryNotice loading={grants.loading} error={grants.error} />
    {grants.data && <Form key={JSON.stringify(grants.data)} initialValues={grants.data} layout="vertical" onFinish={(body: Schemas['GrantsInput']) => void action.run(async signal => {
      await api.PUT('/api/v1/knowledge-bases/{kb_id}/grants', { signal, params: { path: { kb_id: kb.id } }, body: { ...body, revision: grants.data!.revision } }); grants.refresh(); onSaved();
    })}>
      <Form.List name="grants">{(fields, { add, remove }) => <>
        {fields.map(field => <Space key={field.key} align="baseline" wrap>
          <Form.Item name={[field.name, 'subject_type']} label={t.subject} rules={[{ required: true }]}><Select style={{ width: 110 }} options={[{ value: 'user', label: t.user }, { value: 'group', label: t.group }]} /></Form.Item>
          <Form.Item name={[field.name, 'subject_id']} label={t.subjectId} rules={[{ required: true }]}><Input list={`subjects-${kb.id}`} placeholder={t.subjectPlaceholder} /></Form.Item>
          <Form.Item name={[field.name, 'access']} label={t.access} rules={[{ required: true }]}><Select style={{ width: 110 }} options={[{ value: 'read', label: t.read }, { value: 'maintain', label: t.maintain }]} /></Form.Item>
          <Button danger onClick={() => remove(field.name)}>{t.delete}</Button>
        </Space>)}
        <Button onClick={() => add({ subject_type: 'user', access: 'read' })}>{t.addGrant}</Button>
      </>}</Form.List>
      <datalist id={`subjects-${kb.id}`}>{subjects.data?.users.map(u => <option value={u.id} key={u.id}>{u.username}</option>)}{subjects.data?.groups.map(g => <option value={g.id} key={g.id}>{g.name}</option>)}</datalist>
      <Button type="primary" htmlType="submit" loading={action.busy}>{t.saveGrants}</Button>
    </Form>}
  </Card>;
}


