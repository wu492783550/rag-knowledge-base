import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Card, Checkbox, Col, Collapse, Dropdown, Modal, Pagination, Row, Select, Space, Table, Tabs, Tag, Typography } from 'antd';
import { EllipsisOutlined, FileTextOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import type { components } from '../../api/generated/schema';
import { ApiError, api, dataOf } from '../../api/client';
import { ErrorNotice, QueryNotice, useAction, useQuery } from '../../shared/requests';
import { messages as t } from '../../shared/messages';
import { navigate, useRoute } from '../../app/route';
import { EditKnowledgeBase } from './KnowledgeBaseForm';
import { DocumentSegmentForm } from './DocumentSegmentForm';
import { SegmentEditor, defaultRules } from './SegmentEditor';
import { labels as l } from './labels';
import { PublicationPanel } from './PublicationPanel';
import { DocumentGrantsPanel } from './DocumentGrantsPanel';
type Schemas = components['schemas'];

function useIngestionJob(jobId: string | undefined) {
  const query = useQuery(async signal => {
    if (!jobId) return undefined;
    return dataOf(await api.GET('/api/v1/jobs/{job_id}', { signal, params: { path: { job_id: jobId } } }));
  }, [jobId], Boolean(jobId));
  return { ...query, data: query.data?.id === jobId ? query.data : undefined };
}

export function DocumentPanel({ kb, fileList = false }: { kb: Schemas['KBView']; fileList?: boolean }) {
  const { page, editDocument } = useRoute();
  const picker = useRef<HTMLInputElement>(null);
  const [pending, setPending] = useState<{row:Schemas['DocumentView']; kind:'availability' | 'delete'}>();
  const [upload, setUpload] = useState<{ file: File; key: string }>();
  const [rules, setRules] = useState(defaultRules);
  const [custom, setCustom] = useState(false);
  const [mode, setMode] = useState<'general' | 'parent_child' | 'qa'>('general');
  const [document, setDocument] = useState<Schemas['DocumentView']>();
  const [uploaded, setUploaded] = useState<Schemas['UploadView']>();
  const [documentOpen, setDocumentOpen] = useState(false);
  const action = useAction();
  const documents = useQuery(async signal => dataOf(await api.GET('/api/v1/knowledge-bases/{kb_id}/documents', { signal, params: { path: { kb_id: kb.id }, query: { offset: (page - 1) * 20, limit: 20 } } })), [kb.id, page], fileList);
  useEffect(() => {
    if (!fileList || !documentOpen || documents.loading || !document) return;
    if (!documents.data?.items.some(item => item.id === document.id)) {
      setDocumentOpen(false);
      setDocument(undefined);
    }
  }, [documents.data, documents.loading, documentOpen, document, fileList]);
  const maintain = kb.capabilities.includes('knowledge.maintain');
  function preview(row:Schemas['DocumentView']) {
    navigate({versionPage:undefined,chunkPage:undefined});
    setDocument(row); setUploaded(undefined); setDocumentOpen(true);
  }
  if (fileList && editDocument) {
    const editing = documents.data?.items.find(row => row.id === editDocument);
    const close = () => navigate({edit:undefined});
    if (editing && maintain && !editing.disabled) return <DocumentSegmentForm key={editing.id} kb={kb} doc={editing}
      onClose={close} onSaved={result => {
        setDocument(editing); setUploaded(result); setDocumentOpen(false); close(); documents.refresh();
      }} />;
    return <><QueryNotice loading={documents.loading} error={documents.error} />
      {!documents.loading && <p>当前文档无法编辑。</p>}<Button onClick={close}>返回文档</Button></>;
  }
  return <Space direction="vertical" size="large" className="full-width">
    <Card className="document-list-panel" title={<span>{t.documents} <small>{documents.data?.total}</small></span>}
      extra={<Space>{maintain && fileList && <Button type="primary" icon={<PlusOutlined />} disabled={action.busy}
        onClick={() => picker.current?.click()}>添加文档</Button>}
        <Button icon={<ReloadOutlined />} type="text" aria-label={t.refresh} title={t.refresh} onClick={documents.refresh} /></Space>}>
      <ErrorNotice error={action.error} />
      {maintain && <div hidden={fileList && !upload} className="upload-box"><label htmlFor="document-file">{t.chooseFile}</label>
        <input ref={picker} id="document-file" type="file" accept=".txt,.md,.markdown,.pdf,.docx,.pptx,.xlsx" disabled={action.busy} onChange={event => {
          const file = event.target.files?.[0]; setUpload(file ? { file, key: crypto.randomUUID() } : undefined);
        }} />
        <p className="muted">{t.uploadHint}</p>
        {upload && <Button type="link" disabled={action.busy} onClick={() => {
          setCustom(!custom); setUpload({...upload, key:crypto.randomUUID()});
        }}>{custom ? '恢复自动分块' : '配置分段与预览'}</Button>}
        {custom && upload && <SegmentEditor files={[upload.file]} rules={rules} kb={kb.id}
          setRules={value => { setRules(value); setUpload({...upload,key:crypto.randomUUID()}); }}
          mode={mode} setMode={value => { setMode(value); setUpload({...upload,key:crypto.randomUUID()}); }}>
          <div className="upload-library-settings"><strong>本库索引与检索设置</strong> <EditKnowledgeBase kb={kb} inline /></div>
        </SegmentEditor>}
        {(!custom || !upload) && <Select aria-label={l.chunkMode} value={mode} style={{ width: 140, marginRight: 8 }}
          disabled={action.busy} options={(['general', 'parent_child', 'qa'] as const)
            .map(value => ({ value, label: l[value] }))}
          onChange={value => { setMode(value); if (upload) setUpload({ ...upload, key: crypto.randomUUID() }); }} />}
        <Button type="primary" aria-label={t.upload} disabled={!upload || action.busy} loading={action.busy}
          onClick={() => void action.run(async signal => {
          if (!upload) return;
          const form = new FormData(); form.append('file', upload.file);
          form.append('mode', mode);
          if (custom) form.append('segment_rules', JSON.stringify(rules));
          const submit = async (key: string) => dataOf(await api.POST('/api/v1/knowledge-bases/{kb_id}/documents', {
            signal, params: { path: { kb_id: kb.id }, header: { 'idempotency-key': key } },
            body: { file: upload.file.name, mode }, bodySerializer: () => form,
          }));
          let result;
          try {
            result = await submit(upload.key);
          } catch (error) {
            if (!(error instanceof ApiError) ||
              !['upload_document_deleted', 'upload_version_expired'].includes(error.code ?? '')) throw error;
            const key = crypto.randomUUID();
            setUpload({ ...upload, key });
            result = await submit(key);
          }
          if (result.status === 'cancelled') {
            const restarted = dataOf(await api.POST('/api/v1/jobs/{job_id}/retry', {
              signal, params: { path: { job_id: result.job_id } },
            }));
            result = { ...result, status: restarted.status };
          }
          navigate({ chunkPage: undefined }); setDocumentOpen(false); setUploaded(result);
          setDocument({ id: result.document_id, filename: upload.file.name, disabled: false, can_publish: false });
          documents.refresh();
        })}>{t.upload}</Button>
      </div>}
      <QueryNotice loading={documents.loading} error={documents.error} />
      {documents.data && <Table className="document-register" rowKey="id" tableLayout="fixed" dataSource={documents.data.items} columns={[
        { title: '文档名称', render: (_, row) => <div className="register-file">
          <FileTextOutlined className="register-icon" /><div>
            <button className="register-name" onClick={() => preview(row)}>{row.filename}</button>
            {row.active_version_id && <div className="register-version" title={row.active_version_id}>
              当前版本 <code>{row.active_version_id.slice(0,8)}</code>
              <Typography.Text copyable={{text:row.active_version_id, tooltips:['复制完整版本号','已复制']}} />
            </div>}
          </div></div> },
        { title: '文档状态', className:'register-status-cell', width:200, render: (_, row) => <DocumentStatus row={row} /> },
        { title: '操作', className:'register-actions-cell', width:190, render: (_, row) => <div className="register-actions">
          <Button type="link" onClick={() => preview(row)}>{l.preview}</Button>
          {maintain && !row.disabled && <Button type="link" onClick={() => navigate({view:'files', kb:kb.id, edit:row.id})}>编辑分段</Button>}
          {(maintain || (fileList && row.active_version_id)) && <Dropdown trigger={['click']} menu={{items:[
            ...(fileList && row.active_version_id ? [{key:'download', label:t.source}] : []),
            ...(maintain ? [{key:'availability',label:row.disabled ? l.enableDocument : l.disableDocument},
              {key:'delete',danger:true,label:t.delete}] : []),
          ], onClick:({key}) => {
            if (key === 'download' && row.active_version_id) void action.run(signal => downloadVersion(row.active_version_id!,row.filename,signal));
            if (maintain && (key === 'availability' || key === 'delete')) setPending({row,kind:key});
          }}}><Button type="text" icon={<EllipsisOutlined />} aria-label="更多操作" title="更多操作" disabled={action.busy} /></Dropdown>}
          {maintain && row.can_publish && row.first_publication_status !== 'pending' && <Button size="small" onClick={() => void action.run(async signal => {
            await api.POST('/api/v1/documents/{document_id}/first-publication', {signal, params:{path:{document_id:row.id}}});
            documents.refresh();
          })}>{row.first_publication_status === 'failed' ? l.retryPublication : l.publishDocument}</Button>}
        </div> },
      ]} pagination={{ current:page, pageSize:20, total:documents.data.total, hideOnSinglePage:true,
        showSizeChanger:false, onChange:p => { setDocument(undefined); navigate({page:p}); } }} />}
      {pending && <Modal open title={`${pending.kind === 'delete' ? t.delete : pending.row.disabled ? l.enableDocument : l.disableDocument}「${pending.row.filename}」`}
        okText="确定" cancelText="取消" okButtonProps={{danger:pending.kind === 'delete'}} confirmLoading={action.busy}
        onCancel={() => setPending(undefined)} onOk={() => void action.run(async signal => {
          const {row,kind} = pending;
          if (kind === 'delete') {
            await api.DELETE('/api/v1/documents/{document_id}', {signal,params:{path:{document_id:row.id}}});
            if (document?.id === row.id) { setDocument(undefined); setUploaded(undefined); setDocumentOpen(false); }
            if (upload?.file.name === row.filename) setUpload({...upload,key:crypto.randomUUID()});
          } else {
            const updated = dataOf(await api.PUT('/api/v1/documents/{document_id}/availability', {
              signal,params:{path:{document_id:row.id}},body:{disabled:!row.disabled},
            }));
            setDocument(current => current?.id === row.id ? {...current,disabled:updated.disabled} : current);
          }
          setPending(undefined); documents.refresh();
        })}>
        <ErrorNotice error={action.error} />{pending.kind === 'delete' ? t.deleteHint : pending.row.disabled ? '启用后将恢复文档的访问权限设置。' : l.disableDocumentHint}
      </Modal>}
    </Card>
    {document && !documentOpen && <VersionPanel key={`${document.id}:${uploaded?.version_id ?? "browse"}`} document={document} uploaded={uploaded} maintain={maintain} />}
    <Modal open={documentOpen} title={`${t.documentPreview} · ${document?.filename ?? ''}`} width={1040}
      footer={null} destroyOnHidden styles={{ body: { maxHeight: '70vh', overflowY: 'auto' } }}
      onCancel={() => { setDocumentOpen(false); setDocument(undefined); setUploaded(undefined); }}>
      <p className="muted">{t.documentPreviewHint}</p>
      {document && documentOpen && <VersionPanel key={document.id} document={document} maintain={maintain} autoPreview />}
    </Modal>
  </Space>;
}
function DocumentStatus({row}:{row:Schemas['DocumentView']}) {
  let label = '待发布';
  let detail = row.ingestion_status && (t.statuses[row.ingestion_status] ?? row.ingestion_status);
  let tone = 'processing';
  if (row.disabled) { label = l.disabledDocument; tone = 'off'; }
  else if (row.active_version_id) { label = l.publishedCitation; tone = 'ready'; }
  else if (row.ingestion_status === 'review_required') { label = '待复核'; detail = '等待修订'; tone = 'attention'; }
  else if (row.ingestion_status === 'failed' || row.first_publication_status === 'failed') {
    label = row.ingestion_status === 'failed' ? '处理失败' : l.firstPublicationFailed;
    detail = l.publicationErrors[row.publication_error_code ?? ''] || undefined;
    tone = 'attention';
  } else if (row.first_publication_status === 'pending') { label = '发布中'; }
  return <div className="register-status"><span className={'status-pill ' + tone}>{label}</span>
    {detail && <small>{detail}</small>}</div>;
}

export function VersionPanel({ document, uploaded, autoPreview = false, maintain = false, latestFirst = false, onPublished }: {
  document: Schemas['DocumentView']; uploaded?: Schemas['UploadView']; latestFirst?: boolean; autoPreview?: boolean; maintain?: boolean;
  onPublished?: () => void;
}) {
  const { versionPage } = useRoute();
  const versions = useQuery(async signal => {
    const load = async (offset: number, limit = 20) => dataOf(await api.GET('/api/v1/documents/{document_id}/versions', { signal, params: { path: { document_id: document.id }, query: { offset, limit } } }));
    if (!latestFirst) return load((versionPage - 1) * 20);
    const first = await load(0);
    const end = first.total - (versionPage - 1) * 20;
    if (end <= 0) return { ...first, items: [] };
    const offset = Math.max(0, end - 20);
    const batch = offset ? await load(offset, end - offset) : first;
    return { ...batch, items: batch.items.slice(0, end - offset).reverse() };
  }, [document.id, uploaded?.version_id, versionPage, latestFirst]);
  const [selected, setSelected] = useState<string | undefined>(uploaded?.version_id);
  const items = versions.data?.items;
  const selectedItem = items?.find(item => item.id === selected);
  // The created version may fall outside the currently paged historical list.
  // Its IDs come directly from the upload response; the job is reauthorized below.
  const uploadedItem = uploaded && selected === uploaded.version_id
    ? { id: uploaded.version_id, job_id: uploaded.job_id, status: uploaded.status } : undefined;
  const current = versions.error ? undefined : selectedItem ?? uploadedItem
    ?? (latestFirst ? items?.[0] : undefined)
    ?? items?.find(item => item.id === document.active_version_id)
    ?? items?.find(item => item.status === 'preview_ready')
    ?? items?.filter(item => item.status === 'review_required').at(-1) ?? items?.[0];
  const job = useIngestionJob(current?.job_id);
  const options = items?.map(item => {
    const status = job.data?.version_id === item.id ? job.data.status : item.status;
    return {
      value: item.id,
      label: `${new Date(item.created_at).toLocaleString()} · ${t.statuses[status] ?? status} · ${item.id}`,
    };
  }) ?? [];
  if (uploadedItem && !options.some(item => item.value === uploadedItem.id)) {
    const status = job.data?.status ?? uploadedItem.status;
    options.push({ value: uploadedItem.id, label: `${t.statuses[status] ?? status} · ${uploadedItem.id}` });
  }
  return <Card title={`${t.versions} · ${document.filename}`} extra={<Button onClick={() => { versions.refresh(); job.refresh(); }}>{t.refresh}</Button>}>
    <QueryNotice loading={versions.loading} error={versions.error} empty={items?.length === 0} />
    {versions.data && <Pagination current={versionPage} pageSize={20} total={versions.data.total} onChange={p => navigate({ versionPage: p, chunkPage: undefined })} />} 
    {current && <Space direction="vertical" size="large" className="full-width">
      <Select aria-label={t.version} value={current.id} style={{ width: '100%' }} onChange={id => { setSelected(id); navigate({ chunkPage: undefined }); }} options={options} />
      {maintain && job.data?.can_review_pdf && <PDFReview key={current.id} job={job.data} onSubmitted={() => {
        job.refresh(); versions.refresh();
      }} />}
      {maintain && job.data?.can_review_pptx && <PresentationReviewAction key={current.id} versionId={current.id}
        onSubmitted={() => {job.refresh(); versions.refresh();}} />}
      {!!job.data?.reviewed_elements?.length && <Alert type="info" showIcon message={`已提交人工复核，共 ${job.data.reviewed_elements.length} 项`} />}
      {job.data?.review_decision && <Alert type="info" showIcon message="已提交人工复核"
        description={['已核对解析正文。', ...(job.data.review_decision.blank_pages ?? []).map(p => `第 ${p} 页为空白页。`),
          ...(job.data.review_decision.omitted_pages ?? []).map(p => `第 ${p} 页未收录，问答仅使用其余已识别正文。`)].join(' ')} />}
      <Tabs key={current.id} defaultActiveKey={autoPreview ? 'chunks' : 'version'} items={[
        { key: 'chunks', label: '分块预览', children: <>
          <QueryNotice loading={job.loading} error={job.error} />
          {job.data?.can_preview_review && job.data.review_locations && Object.keys(job.data.review_locations).length > 0 &&
            <FailedReview locations={job.data.review_locations} />}
          {job.data?.status === 'failed' ? <JobPanel job={job} versionId={current.id} document={document} maintain={maintain} />
            : job.data && (job.data.status === 'preview_ready' || job.data.can_preview_review
            ? <ChunkPreview versionId={current.id} /> : <Typography.Text>{t.statuses[job.data.status] ?? job.data.status}</Typography.Text>)}
          {job.data?.can_preview_review && !job.data.can_review_pptx && document.filename.toLowerCase().endsWith('.pptx') && <PresentationReview versionId={current.id} />}
        </> },
        { key: 'version', label: '版本与发布', children: <JobPanel key={current.id} job={job} versionId={current.id} document={document}
          maintain={maintain} onPublished={onPublished} /> },
        ...(maintain ? [{ key: 'grants', label: '访问权限', children: <DocumentGrantsPanel document={document.id} /> }] : []),
      ]} />
    </Space>}
  </Card>;
}
export async function downloadVersion(versionId: string, filename: string, signal: AbortSignal) {
  const result = await api.GET('/api/v1/versions/{version_id}/source', {
    signal, params: { path: { version_id: versionId } }, parseAs: 'blob',
  });
  const url = URL.createObjectURL(dataOf(result));
  const link = window.document.createElement('a'); link.href = url; link.download = filename; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function JobPanel({ job, versionId, document, maintain, autoPreview = false, onPublished }: {
  job: ReturnType<typeof useIngestionJob>; versionId: string;
  document: Schemas['DocumentView']; maintain: boolean; autoPreview?: boolean; onPublished?: () => void;
}) {
  const action = useAction();
  const [showChunks, setShowChunks] = useState(autoPreview);
  const current = job.data;
  const reviewLocations = current?.review_locations ?? {};
  const review = current?.status === 'review_required';
  const presentation = document.filename.toLowerCase().endsWith('.pptx');
  const canPreview = current?.status === 'preview_ready' || current?.can_preview_review;
  return <>
    <QueryNotice loading={job.loading} error={job.error} />
    <ErrorNotice error={action.error} />
    {current && <>
      <div role="status"><Tag color={review ? 'warning' : current.status === 'preview_ready' ? 'success' : 'default'}>{t.statuses[current.status] ?? current.status}</Tag> {t.attempts}：{current.attempts}</div>
      {review && !current.can_review_pdf && <Alert type="warning" showIcon message={current.can_review_pptx ? '请点击“处理 PPTX 复核”，核对幻灯片后即可提交发布。' : presentation ? l.presentationReview : l.parsedReview} />}
      {current.error_code && <p>{t.failure}：{t.errors[current.error_code] ?? t.processFailure}</p>}
      {review && Object.keys(reviewLocations).length > 0 && <FailedReview locations={reviewLocations} />}
      <Space wrap>
        {current.can_retry && <Button loading={action.busy} onClick={() => void action.run(async signal => { dataOf(await api.POST('/api/v1/jobs/{job_id}/retry', { signal, params: { path: { job_id: current.id } } })); job.refresh(); })}>{current.status === 'cancelled' ? l.restartProcessing : t.retry}</Button>}
        {current.can_cancel && <Button loading={action.busy} onClick={() => void action.run(async signal => { dataOf(await api.POST('/api/v1/jobs/{job_id}/cancel', { signal, params: { path: { job_id: current.id } } })); job.refresh(); })}>{t.cancel}</Button>}
        {canPreview && <Button onClick={() => setShowChunks(true)}>{t.chunks}</Button>}
        <Button loading={action.busy} onClick={() => void action.run(signal => downloadVersion(versionId, document.filename, signal))}>{t.source}</Button>
      </Space>
      {current.can_preview_review && !current.can_review_pptx && presentation && <PresentationReview versionId={versionId} />}
      {showChunks && canPreview && <ChunkPreview versionId={versionId} />}
      {maintain && current.status === 'preview_ready' &&
        <PublicationPanel version={versionId} document={document.id} onPublished={onPublished} />}
    </>}
  </>;
}

function PDFReview({ job, onSubmitted }: {job: Schemas['JobView']; onSubmitted: () => void}) {
  const [open, setOpen] = useState(false);
  const [verified, setVerified] = useState(false);
  const [choices, setChoices] = useState<Record<string, 'blank' | 'omit'>>({});
  const action = useAction();
  const missing = job.review_locations?.pdf_page_unreadable ?? [];
  const source = '/api/v1/versions/' + encodeURIComponent(job.version_id) + '/source?inline_pdf=true';
  return <>
    <Button type="primary" onClick={() => setOpen(true)}>处理 PDF 复核</Button>
    <Modal open={open} title="处理 PDF 复核" onCancel={() => setOpen(false)} cancelText="稍后处理"
      okText="确认并自动发布" confirmLoading={action.busy}
      okButtonProps={{disabled:!verified || missing.some(p => !choices[p])}}
      onOk={() => void action.run(async signal => {
        await api.POST('/api/v1/versions/{version_id}/pdf-review', {
          signal, params:{path:{version_id:job.version_id}}, body:{checked_text:true,
            blank_pages:missing.filter(p => choices[p] === 'blank').map(Number),
            omitted_pages:missing.filter(p => choices[p] === 'omit').map(Number)},
        });
        setOpen(false); onSubmitted();
      })}>
      <p>对照原件和分块预览核对正文与表格。提交后，系统将为确认的正文构建索引并自动发布。</p>
      <a href={source} target="_blank" rel="noopener noreferrer">在浏览器查看原 PDF</a>
      {missing.map(page => <div key={page} style={{margin:'14px 0'}}>
        <a href={source + '#page=' + page} target="_blank" rel="noopener noreferrer">查看第 {page} 页</a>
        <p>此页没有提取到可验证文字。</p>
        <Select aria-label={'第 ' + page + ' 页处理方式'} style={{width:'100%'}} value={choices[page]}
          placeholder="选择此页处理方式" onChange={value => setChoices({...choices, [page]:value})}
          options={[{value:'blank',label:'已核对，是空白页'}, {value:'omit',label:'仅收录可读正文，跳过此页'}]} />
      </div>)}
      <p><Checkbox checked={verified} onChange={e => setVerified(e.target.checked)}>已核对分块，确认收录这些正文</Checkbox></p>
      <ErrorNotice error={action.error} />
    </Modal>
  </>;
}

function FailedReview({ locations }: { locations: Record<string, string[]> }) {
  return <Alert type="warning" showIcon message={l.reviewItems} description={<ul>
    {Object.entries(locations).map(([reason, examples]) => <li key={reason}>
      {l.failedReviewReasons[reason] ?? l.sourceReview}
      {examples.length > 0 && ` · ${examples.map(location => reason.startsWith('pdf_')
        || reason === 'chart_content_missing' ? l.sourcePage(Number(location), Number(location)) : location).join('、')}`}
    </li>)}
  </ul>} />;
}

function PresentationReviewAction({versionId, onSubmitted}: {versionId:string; onSubmitted:() => void}) {
  const [open,setOpen] = useState(false);
  return <>
    <Button type="primary" onClick={() => setOpen(true)}>处理 PPTX 复核</Button>
    <Modal open={open} title="处理 PPTX 复核" width={900} footer={null}
      styles={{body:{maxHeight:'72vh',overflowY:'auto'}}} onCancel={() => setOpen(false)}>
      <PresentationReview versionId={versionId} onSubmitted={() => {setOpen(false); onSubmitted();}} />
    </Modal>
  </>;
}

function PresentationReview({ versionId, onSubmitted }: { versionId: string; onSubmitted?: () => void }) {
  const [checked,setChecked] = useState<string[]>([]);
  const action = useAction();
  const review = useQuery(async signal => dataOf(await api.GET('/api/v1/versions/{version_id}/review-items', {
    signal, params: { path: { version_id: versionId } },
  })), [versionId]);
  return <section aria-label={l.reviewItems}>
    <Typography.Title level={3}>{l.reviewItems}</Typography.Title>
    <QueryNotice loading={review.loading} error={review.error} empty={review.data?.length === 0} />
    {!!review.data?.length && <>
      <Typography.Paragraph>{l.reviewInstructions}</Typography.Paragraph>
      {onSubmitted && <Space wrap style={{marginBottom:12}}>
        <Checkbox checked={checked.length === review.data.length} indeterminate={checked.length > 0 && checked.length < review.data.length}
          onChange={e => setChecked(e.target.checked ? review.data!.map(item => item.element_id) : [])}>
          我已核对全部 {review.data.length} 项
        </Checkbox>
        <Button type="primary" loading={action.busy} disabled={checked.length !== review.data.length}
          onClick={() => void action.run(async signal => {
            await api.POST('/api/v1/versions/{version_id}/pptx-review', {signal,params:{path:{version_id:versionId}},
              body:{checked_elements:checked}});
            onSubmitted();
          })}>确认并自动发布</Button>
      </Space>}
      <ErrorNotice error={action.error} />
      <Collapse accordion items={review.data.map(item => ({
        key: item.element_id,
        label: l.reviewItem(item.slide, item.reasons.map(reason => l.reviewReasons[reason].name).join('、')),
        children: <>
          {onSubmitted && <Checkbox checked={checked.includes(item.element_id)} onChange={e => {
            setChecked(previous => e.target.checked ? [...previous,item.element_id] : previous.filter(id => id !== item.element_id));
          }}>已核对此项</Checkbox>}
          {item.reasons.map(reason => <Typography.Paragraph key={reason}>{l.reviewReasons[reason].check}</Typography.Paragraph>)}
          <Row gutter={[16, 16]}>
            <Col xs={24} md={12}>
              <Typography.Title level={5}>{l.reviewOriginalImage}</Typography.Title>
              {item.has_image
                ? <PresentationReviewImage key={item.element_id} versionId={versionId} item={item} />
                : <Typography.Paragraph>{l.reviewOriginalSlide(item.slide)}</Typography.Paragraph>}
            </Col>
            <Col xs={24} md={12}>
              <Typography.Title level={5}>{l.reviewExtractedText}</Typography.Title>
              <pre className="chunk-text">{item.excerpt}</pre>
            </Col>
          </Row>
        </>,
      }))} />
    </>}
  </section>;
}

function PresentationReviewImage({ versionId, item }: {
  versionId: string; item: Schemas['PresentationReviewItem'];
}) {
  const [failed, setFailed] = useState(false);
  if (failed) return <Typography.Paragraph>{l.reviewImageUnavailable}</Typography.Paragraph>;
  return <img loading="lazy"
    src={`/api/v1/versions/${encodeURIComponent(versionId)}/review-items/${encodeURIComponent(item.element_id)}/image`}
    alt={l.sourcePage(item.slide, item.slide) + ' ' + l.reviewOriginalImage}
    style={{ maxWidth: '100%', height: 'auto' }} onError={() => setFailed(true)} />;
}

export function chunkLocation(row: Pick<Schemas['ChunkView'], 'location' | 'heading_path'>): string {
  const source = row.location.rag_source_v1;
  const spans: unknown[] = source && typeof source === 'object' && 'spans' in source
    && Array.isArray(source.spans) ? source.spans : [];
  const positions = new Set<string>();
  let needsTableReview = false;
  let needsReview = false;
  for (const span of spans) {
    if (!span || typeof span !== 'object') continue;
    if ('table_review' in span && span.table_review === true) needsTableReview = true;
    if ('review_required' in span && span.review_required === true) needsReview = true;
    if ('page_span' in span && Array.isArray(span.page_span)
        && span.page_span.length === 2 && span.page_span.every(isSourceNumber)
        && span.page_span[0] <= span.page_span[1]) {
      const [start, end] = span.page_span;
      positions.add(l.sourcePage(start, end));
    } else if ('page' in span && isSourceNumber(span.page)) {
      positions.add(l.sourcePage(span.page, span.page));
    } else if ('line' in span && isSourceNumber(span.line)) {
      positions.add(l.sourceLine(span.line));
    }
  }
  if (typeof row.location.location === 'string') {
    for (const value of row.location.location.split('|')) {
      const match = /^(page|line):([1-9]\d*)$/.exec(value);
      if (!match || !isSourceNumber(Number(match[2]))) continue;
      const number = Number(match[2]);
      positions.add(match[1] === 'page' ? l.sourcePage(number, number) : l.sourceLine(number));
    }
  }
  return [[...positions].join('、'), row.heading_path.join(' / '), needsTableReview ? l.tableReview : '',
    needsReview ? l.sourceReview : '']
    .filter(Boolean).join(' · ');
}

function isSourceNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0;
}

export function ChunkContent({ row }: { row: Schemas['ChunkView'] }) {
  const pair = row.location.qa;
  if (pair && typeof pair === 'object' && 'question' in pair && 'answer' in pair
      && typeof pair.question === 'string' && typeof pair.answer === 'string') {
    return <div className="chunk-text"><strong>{l.generatedQuestion}</strong> {pair.question}
      <br /><strong>{l.answer}</strong> {pair.answer}</div>;
  }
  return <pre className="chunk-text">{row.text}</pre>;
}

function ChunkPreview({ versionId }: { versionId: string }) {
  const { chunkPage: page } = useRoute();
  const chunks = useQuery(async signal => dataOf(await api.GET('/api/v1/versions/{version_id}/chunks', { signal, params: { path: { version_id: versionId }, query: { offset: (page - 1) * 20, limit: 20 } } })), [versionId, page]);
  const rows = chunks.data?.items.map(row => ({ ...row, sourceLocation: chunkLocation(row) }));
  const hasLocations = rows?.some(row => row.sourceLocation);
  return <section aria-label={t.chunks}><Typography.Title level={3}>{t.chunks}</Typography.Title>
    <QueryNotice loading={chunks.loading} error={chunks.error} empty={chunks.data?.items.length === 0} />
    {!!rows?.length && !hasLocations && <Typography.Paragraph type="secondary">{l.noSourceLocation}</Typography.Paragraph>}
    {chunks.data && <Table rowKey="id" dataSource={rows} columns={[
      ...(hasLocations ? [{ title: t.location, dataIndex: 'sourceLocation' }] : []),
      { title: t.chunks, render: (_, row) => <ChunkContent row={row} /> },
    ]} pagination={{ current: page, pageSize: 20, total: chunks.data.total, onChange: p => navigate({ chunkPage: p }) }} />}
  </section>;
}






