import { useRef, useState } from 'react';
import { Button, Form, Result, Space, Steps } from 'antd';
import { ArrowLeftOutlined, CloudUploadOutlined, DeleteOutlined, FileTextOutlined, FolderAddOutlined, GlobalOutlined, ReadOutlined } from '@ant-design/icons';
import { api, dataOf } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { openPage } from '../../app/route';
import { messages as t } from '../../shared/messages';
import { ErrorNotice, useAction } from '../../shared/requests';
import { BasicFields, IndexFields } from './KnowledgeBaseForm';
import { defaultRules, SegmentEditor, type SegmentMode } from './SegmentEditor';

type Body = components['schemas']['KBCreate'];

async function filesFromDrop(transfer: DataTransfer, remaining: number) {
  const result: File[] = [];
  async function collect(entry: FileSystemEntry) {
    if (entry.isFile) {
      if (result.length >= remaining) throw Error('每批最多导入 5 个文件。');
      const file = await new Promise<File>((resolve, reject) => (entry as FileSystemFileEntry).file(resolve, reject));
      result.push(file);
      return;
    }
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    for (;;) {
      const entries = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject));
      if (!entries.length) break;
      for (const child of entries) await collect(child);
    }
  }
  const entries = Array.from(transfer.items).map(item => item.webkitGetAsEntry?.());
  if (!entries.some(Boolean)) return Array.from(transfer.files);
  for (const entry of entries) if (entry) await collect(entry);
  return result;
}

export function CreateKnowledgeBase() {
  const [form] = Form.useForm<Body>();
  const [step, setStep] = useState(0);
  const [source, setSource] = useState<'file' | 'empty'>('file');
  const [uploads, setUploads] = useState<{ file: File; key: string }[]>([]);
  const picker = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const [reading, setReading] = useState(false);
  const [fileError, setFileError] = useState('');
  const [rules, setRules] = useState(defaultRules);
  const [sent, setSent] = useState<string[]>([]);
  function addFiles(files: File[]) {
    if (!files.length) return;
    if (files.length + uploads.length > 5) { setFileError('每批最多导入 5 个文件。'); return; }
    const invalid = files.find(file => !/\.(txt|md|markdown|pdf|docx|pptx|xlsx)$/i.test(file.name));
    if (invalid) { setFileError('暂不支持此文件格式：' + invalid.name); return; }
    const oversized = files.find(file => file.size > 15 * 1024 * 1024);
    if (oversized) { setFileError('文件超过 15 MB：' + oversized.name); return; }
    const empty = files.find(file => !file.size);
    if (empty) { setFileError('文件内容为空：' + empty.name); return; }
    setFileError('');
    setUploads([...uploads, ...files.map(file => ({file, key:crypto.randomUUID()}))]);

  }
  const [mode, setMode] = useState<SegmentMode>('general');
  const [kb, setKb] = useState<string>();
  const action = useAction();
  const hasFile = source === 'file' && uploads.length > 0;
  const finish = () => void action.run(async signal => {
    const values = await form.validateFields();
    values.name = hasFile
      ? (uploads[0].file.name.replace(/\.[^.]+$/, '') || uploads[0].file.name).slice(0, 200)
      : form.getFieldValue('name');
    if (!hasFile) values.description = form.getFieldValue('description');
    const id = kb ?? dataOf(await api.POST('/api/v1/knowledge-bases', { signal, body: values })).id;
    setKb(id);
    for (const upload of source === 'file' ? uploads : []) {
      if (sent.includes(upload.key)) continue;
      const body = new FormData();
      body.append('file', upload.file);
      body.append('mode', mode);
      body.append('segment_rules', JSON.stringify(rules));
      await api.POST('/api/v1/knowledge-bases/{kb_id}/documents', {
        signal, params: { path: { kb_id: id }, header: { 'idempotency-key': upload.key } },
        body: { file: upload.file.name, mode }, bodySerializer: () => body,
      });
      setSent(previous => [...previous, upload.key]);
    }
    setStep(2);
  });
  const stepActions = <footer className="segment-actions"><Button disabled={action.busy || !!kb} onClick={() => setStep(0)}>上一步</Button>
            <Button type="primary" disabled={false} loading={action.busy} onClick={finish}>
              {kb ? '重试上传' : hasFile ? '创建并开始处理' : t.createKB}
            </Button>
            {kb && <Button disabled={false} onClick={() => openPage('files', kb)}>进入已创建的知识库</Button>}
          </footer>;
  return <div className="create-flow">
    <header className="create-header">
      <Button type="text" icon={<ArrowLeftOutlined />} disabled={action.busy} onClick={() => openPage('knowledge')}>知识库</Button>
      <Steps size="small" current={step} items={[{ title: '选择数据源' }, { title: '文本分段与清洗' }, { title: '处理并完成' }]} />
    </header>
    <div className={'create-body' + (step === 0 ? ' source-body' : step === 1 && hasFile ? ' processing-body' : '')}>
    <ErrorNotice error={action.error} />
    {step === 2 ? <Result status="success" title={hasFile ? '文档已提交处理' : '知识库已创建'}
      subTitle={hasFile ? uploads.map(item => item.file.name).join('、') : form.getFieldValue('name')} extra={<Space>
        <Button type="primary" onClick={() => openPage('files', kb)}>进入文档管理</Button>
        {hasFile && <Button onClick={() => openPage('jobs', kb)}>查看处理任务</Button>}
        <Button onClick={() => openPage('knowledge', kb)}>知识库详情</Button>
      </Space>} /> :
      <Form form={form} layout="vertical" disabled={action.busy || !!kb}
        initialValues={{ retrieval_defaults: { mode: 'hybrid', semantic_weight: 0.7, limit: 3, max_rounds: 1, rerank: false } }}>
        {step === 0 && (source === 'file' ? <div className="source-step">
          <h1>选择数据源</h1>
          <div className="source-methods">
            <div className="selected"><FileTextOutlined /><strong>导入本地文档</strong></div>
            <div aria-disabled="true"><ReadOutlined /><span>Notion 内容<small>尚未接入</small></span></div>
            <div aria-disabled="true"><GlobalOutlined /><span>Web 站点<small>尚未接入</small></span></div>
          </div>
          <h2>上传文件</h2>
          <div className="source-drop" aria-busy={reading} onDragOver={e => e.preventDefault()}
            onDrop={async e => {
              e.preventDefault();
              if (reading) return;
              setReading(true);
              try { addFiles(await filesFromDrop(e.dataTransfer, 5 - uploads.length)); }
              catch (error) { setFileError(error instanceof Error ? error.message : '无法读取拖入的文件。'); }
              finally { setReading(false); }
            }}>
            <div className="source-drop-actions"><CloudUploadOutlined className="source-upload-icon" /><span>拖入文件或文件夹，或</span>
            <Space><Button type="link" disabled={reading} onClick={() => picker.current?.click()}>选择文件</Button>
              <Button type="link" disabled={reading} onClick={() => folder.current?.click()}>选择文件夹</Button></Space></div>
            <small>TXT、Markdown、DOCX、PDF、PPTX、XLSX · 每批最多 5 个 · 单文件上限 15 MB</small>
            <input ref={picker} hidden type="file" multiple aria-label={t.chooseFile} accept=".txt,.md,.markdown,.pdf,.docx,.pptx,.xlsx"
              onChange={e => { addFiles(Array.from(e.target.files ?? [])); e.target.value = ''; }} />
            <input ref={node => { folder.current = node; node?.setAttribute('webkitdirectory', ''); }} hidden
              type="file" multiple aria-label="导入文件夹" onChange={e => { addFiles(Array.from(e.target.files ?? [])); e.target.value = ''; }} />
          </div>
          {fileError && <p role="alert" className="source-error">{fileError}</p>}
          {uploads.length > 0 && <ul className="source-files">{uploads.map(item => <li key={item.key}>
            <FileTextOutlined /><div><strong>{item.file.name}</strong><small>
              {item.file.name.split('.').pop()?.toUpperCase()} · {(item.file.size / 1024 / 1024).toFixed(2)} MB
            </small></div>
            <Button type="text" aria-label={'移除 ' + item.file.name} icon={<DeleteOutlined />} disabled={reading}
              onClick={() => { setUploads(uploads.filter(other => other.key !== item.key)); setFileError(''); }} />
          </li>)}</ul>}
          <div className="source-next"><Button type="primary" disabled={!uploads.length || reading} onClick={() => setStep(1)}>下一步</Button></div>
          <Button type="link" aria-label="创建空知识库" icon={<FolderAddOutlined />} disabled={reading} onClick={() => setSource('empty')}>创建空知识库</Button>
        </div> : <section className="empty-library">
          <h1>创建空知识库</h1><BasicFields />
          <Space><Button onClick={() => setSource('file')}>返回数据源</Button>
            <Button type="primary" onClick={async () => {
              try { await form.validateFields(['name', 'description']); setStep(1); } catch { /* Inline validation. */ }
            }}>下一步</Button></Space>
        </section>)}
        {step === 1 && <>
          {hasFile ? <SegmentEditor files={uploads.map(item => item.file)} rules={rules} setRules={setRules}
            mode={mode} setMode={setMode}><IndexFields />{stepActions}</SegmentEditor> : <><IndexFields />{stepActions}</>}

        </>}
      </Form>}
    </div>
  </div>;
}
