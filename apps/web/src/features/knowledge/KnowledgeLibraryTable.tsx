import { Button, Card, Table } from 'antd';
import { api, dataOf } from '../../api/client';
import { navigate, useRoute } from '../../app/route';
import { messages as t } from '../../shared/messages';
import { QueryNotice, useQuery } from '../../shared/requests';

const publicationLabels = {
  unpublished:'未发布', publishing:'发布中', partial:'部分已发布', published:'已发布', review:'待复核', failed:'发布失败',
};
const dateFormat = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit',
  day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false});

function libraryTime(value: string | null, fallback: string) {
  return value ? <time dateTime={value}>{dateFormat.format(new Date(value))}</time> : <span className="muted">{fallback}</span>;
}

export function KnowledgeLibraryTable({ title, nameLabel }: { title: string; nameLabel: string }) {
  const { page } = useRoute();
  const list = useQuery(async signal => dataOf(await api.GET('/api/v1/knowledge-bases', {
    signal, params: { query: { offset: (page - 1) * 20, limit: 20 } },
  })), [page]);
  return <Card className="library-register" title={title} extra={<Button onClick={list.refresh}>{t.refresh}</Button>}>
    <QueryNotice loading={list.loading} error={list.error} empty={list.data?.total === 0} />
    {list.data && list.data.total > 0 && <Table tableLayout="fixed" rowKey="id" dataSource={list.data.items} columns={[
      { title: nameLabel, render: (_, row) => <div><button className="register-name" onClick={() => navigate({kb:row.id,page:undefined})}>{row.name}</button>
        {row.description && <p className="library-description">{row.description}</p>}</div> },
      { title:'问答状态', width:100, render:(_, row) => <span className="register-status"><span className={'status-pill ' + (row.can_answer ? 'ready' : 'off')}>{row.can_answer ? '可问答' : '暂不可用'}</span></span> },
      { title:'发布状态', width:110, render:(_, row) => publicationLabels[row.publication_status] },
      { title:'发布时间', width:155, render:(_, row) => libraryTime(row.published_at,
        ['published','partial'].includes(row.publication_status) ? '历史未记录' : '—') },
      { title:'创建时间', width:155, render:(_, row) => libraryTime(row.created_at, '历史未记录') },
    ]} pagination={{ current: page, pageSize: 20, showSizeChanger: false, hideOnSinglePage:true, total: list.data.total, onChange: p => navigate({ page: p }) }} />}
  </Card>;
}
