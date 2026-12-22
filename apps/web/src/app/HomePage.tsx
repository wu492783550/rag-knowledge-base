import { Button, Card, Space, Table, Typography } from 'antd';
import { openPage, openSearch } from './route';
import { useKnowledgeBases } from '../features/knowledge/KnowledgeBaseSelector';
import { EditKnowledgeBase } from '../features/knowledge/KnowledgeBaseForm';
import { QueryNotice } from '../shared/requests';

export function HomePage({ capabilities }: { capabilities: string[] }) {
  return <><Typography.Title level={2}>首页</Typography.Title>
    {capabilities.includes('knowledge.read') && <Libraries canCreate={capabilities.includes('knowledge.create')} />}</>;
}
function Libraries({ canCreate }: { canCreate: boolean }) {
  const { list } = useKnowledgeBases();
  return <Card title="我的知识库" extra={<Space>
    {canCreate && <Button type="primary" onClick={() => openSearch('?view=knowledge&create=1')}>创建知识库</Button>}
    <Button onClick={list.refresh}>刷新</Button></Space>}>
    <QueryNotice loading={list.loading} error={list.error} empty={list.data?.length === 0} />
    {!!list.data?.length && <Table rowKey="id" dataSource={list.data} pagination={{ pageSize: 10 }} columns={[
      { title: '知识库名称', render: (_, row) => <Button type="link" onClick={() => openPage('knowledge', row.id)}>{row.name}</Button> },
      { title: '描述', dataIndex: 'description' },
      { title: '快捷操作', render: (_, row) => <Space wrap>
        <Button onClick={() => openPage('questions', row.id)}>知识问答</Button>
        {row.capabilities.includes('knowledge.maintain') && <>
          <EditKnowledgeBase kb={row} onSaved={list.refresh} />
          <Button onClick={() => openPage('files', row.id)}>上传文档</Button>
          <Button onClick={() => openSearch('?' + new URLSearchParams({ view: 'jobs', kb: row.id, status: 'review_required' }))}>待复核任务</Button>
        </>}
      </Space> },
    ]} />}
  </Card>;
}
