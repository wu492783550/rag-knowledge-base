import { useState, type ReactNode } from 'react';
import { Button, Checkbox, Form, Input, InputNumber, Radio, Select, Space } from 'antd';
import { ApartmentOutlined, FileSearchOutlined, FileTextOutlined, PartitionOutlined } from '@ant-design/icons';
import { api, dataOf } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { ErrorNotice, useAction } from '../../shared/requests';

export const defaultRules: { separator:string; length:number; overlap:number; clean_whitespace:boolean; remove_links:boolean; qa_language?: 'zh-CN' | 'en' | null } = { separator: '\n\n', length: 1024, overlap: 50, clean_whitespace: false, remove_links: false };
export type SegmentMode = 'general' | 'parent_child' | 'qa';
export type Rules = typeof defaultRules;
type Preview = components['schemas']['SegmentPreview'];

export function SegmentEditor({ files, rules, setRules, mode, setMode, kb, children }: {
  files: File[]; rules: Rules; setRules: (value: Rules) => void;
  mode: SegmentMode; setMode: (mode: SegmentMode) => void; kb?: string; children?: ReactNode;
}) {
  const [index, setIndex] = useState(0);
  const file = files[index] ?? files[0];
  const [result, setResult] = useState<{ file: File; key: string; data: Preview }>();
  const action = useAction();
  const key = JSON.stringify([rules, mode]);
  const data = result?.file === file && result?.key === key ? result.data : undefined;
  const preview = () => void action.run(async signal => {
    const payload = new FormData();
    payload.append('file', file);
    payload.append('segment_rules', JSON.stringify(rules));
    if (kb) payload.append('kb_id', kb);
    const data = dataOf(await api.POST('/api/v1/segment-preview', { signal, body: {
      file: file.name, segment_rules: JSON.stringify(rules), kb_id: kb,
    }, bodySerializer: () => payload }));
    setResult({ file, key, data });
  });
  return <div className="segment-layout">
    <div className="segment-controls"><h3>分段设置</h3>
      {(['general','parent_child'] as const).map(kind => {
        const selected = kind === (mode === 'parent_child' ? mode : 'general');
        return <section key={kind} className={'segment-choice' + (selected ? ' selected' : '')}>
          <Radio name="segment-structure" checked={selected} onChange={() => setMode(kind)}>
            <span className="choice-caption">{kind === 'general' ? <PartitionOutlined /> : <ApartmentOutlined />}
              <span><strong>{kind === 'general' ? '通用分段' : '父子分段'}</strong>
              <small>{kind === 'general' ? '以同一分块进行检索并返回原文。' : '以子块检索，返回对应的父块上下文。'}</small></span>
            </span>
          </Radio>
          {selected && <div className="segment-rules">
      <div className="segment-dimensions"><Form.Item label="分段标识符" htmlFor="segment-separator"><Input id="segment-separator" value={rules.separator.replaceAll('\n', '\\n')} maxLength={32}
        onChange={e => setRules({ ...rules, separator: e.target.value.replaceAll('\\n', '\n') })} /></Form.Item>
      <Form.Item label="分段最大长度（字符）" htmlFor="segment-length"><InputNumber id="segment-length" value={rules.length} min={64} max={4096} precision={0}
        onChange={v => v && setRules({ ...rules, length:v, overlap:Math.min(rules.overlap, Math.floor(v/2)) })} /></Form.Item>
        <Form.Item label="重叠长度（字符）" htmlFor="segment-overlap"><InputNumber id="segment-overlap" value={rules.overlap} min={0} max={Math.min(512, Math.floor(rules.length/2))} precision={0}
          onChange={v => setRules({ ...rules, overlap:v ?? 0 })} /></Form.Item></div>
      <h4>文本预处理规则</h4><Space direction="vertical">
        <Checkbox checked={rules.clean_whitespace} onChange={e => setRules({...rules, clean_whitespace:e.target.checked})}>合并连续空白</Checkbox>
        <Checkbox checked={rules.remove_links} onChange={e => setRules({...rules, remove_links:e.target.checked})}>移除网址和电子邮件地址</Checkbox>
      </Space>
        {mode !== 'parent_child' && <div className="qa-choice"><Space wrap><Checkbox checked={mode === 'qa'} onChange={e => setMode(e.target.checked ? 'qa' : 'general')}>使用 Q&amp;A 分段</Checkbox>
          <Select disabled={mode !== 'qa'} aria-label="问题语言" value={rules.qa_language ?? 'zh-CN'}
            onChange={value => setRules({...rules, qa_language:value})} options={[{value:'zh-CN',label:'简体中文'}, {value:'en',label:'英语'}]} /></Space>
          {mode === 'qa' && <p>生成问答会调用知识库使用的生成模型。</p>}
        </div>}
        <Space className="segment-tools"><Button icon={<FileSearchOutlined />} onClick={preview} loading={action.busy} disabled={!file}>预览分块</Button>
          <Button onClick={() => { setRules(defaultRules); setMode('general'); setResult(undefined); }}>重置</Button></Space>
      </div>}</section>;
      })}
      {children}
    </div>
    <aside className="segment-preview"><header><h3>{mode === 'qa' ? '问答生成前的原文分块' : mode === 'parent_child' ? '父块预览' : '分块预览'}</h3>
      {files.length > 1 ? <Select aria-label="预览文件" value={Math.min(index, files.length-1)} onChange={setIndex}
        options={files.map((item,i) => ({value:i,label:item.name}))} /> : <p className="preview-file"><FileTextOutlined /> {file?.name}</p>}</header>
      <div className="preview-body">
      <ErrorNotice error={action.error} />
      {data ? <><p>共 {data.total} 块，展示前 {data.chunks.length} 块</p>
        {data.chunks.map((text,i) => <article key={i}><strong>分块 {i+1}</strong><p>{text}</p></article>)}</> :
        <div className="preview-empty"><FileSearchOutlined /><p>点击“预览分块”查看当前参数的处理结果。</p></div>}
      </div>
    </aside>
  </div>;
}
