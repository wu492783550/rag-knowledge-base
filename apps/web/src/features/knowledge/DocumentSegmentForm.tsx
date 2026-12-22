import { useState } from 'react';
import { Button, Form } from 'antd';
import { api, dataOf } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { ErrorNotice, QueryNotice, useAction, useQuery } from '../../shared/requests';
import { useRoute } from '../../app/route';
import { EditKnowledgeBase, IndexFields } from './KnowledgeBaseForm';
import { SegmentEditor, defaultRules, type SegmentMode, type Rules } from './SegmentEditor';

type S = components['schemas'];
type Props = { kb: S['KBView']; doc: S['DocumentView']; onClose: () => void; onSaved: (value: S['UploadView']) => void };

export function DocumentSegmentForm(props: Props) {
  const {doc} = props;
  const source = useQuery(async signal => {
    const settings = dataOf(await api.GET('/api/v1/documents/{document_id}/segment-settings', {
      signal, params:{path:{document_id:doc.id}},
    }));
    const blob = dataOf(await api.GET('/api/v1/versions/{version_id}/source', {
      signal, params:{path:{version_id:settings.version_id}}, parseAs:'blob',
    }));
    return {settings, file:new File([blob], doc.filename, {type:blob.type})};
  }, [doc.id, doc.filename]);
  return <section className="document-segment-page"><header className="edit-heading"><Button type="text" onClick={props.onClose}>返回文档</Button><h2>编辑分段</h2><span>{doc.filename}</span></header>
    <QueryNotice loading={source.loading} error={source.error} />
    {source.data ? <EditForm {...props} {...source.data} /> : <Button onClick={props.onClose}>返回文档</Button>}
  </section>;
}

function EditForm({kb, file, settings, onClose, onSaved}: Props & {
  file:File; settings:S['DocumentSegmentSettings'];
}) {
  const [rules, setRules] = useState<Rules>({...defaultRules, ...settings.rules});
  const [mode, setMode] = useState<SegmentMode>(settings.mode);
  const [key, setKey] = useState(() => crypto.randomUUID());
  const action = useAction();
  const route = useRoute();
  const profiles = useQuery(async signal => dataOf(await api.GET('/api/v1/knowledge-bases/{kb_id}/retrieval-profiles', {
    signal, params:{path:{kb_id:kb.id}},
  })), [kb.id, route.settings]);
  const latest = profiles.data?.items[0];
  return <Form layout="vertical" disabled={action.busy} onFinish={() => void action.run(async signal => {
    const payload = new FormData();
    payload.append('file', file); payload.append('mode', mode);
    payload.append('source_version_id', settings.version_id);
    payload.append('segment_rules', JSON.stringify(rules));
    const response = dataOf(await api.POST('/api/v1/knowledge-bases/{kb_id}/documents', {
      signal, params:{path:{kb_id:kb.id}, header:{'idempotency-key':key}},
      body:{file:file.name, mode, source_version_id:settings.version_id}, bodySerializer:() => payload,
    }));
    onSaved(response);
  })}>
    {settings.rules === null && <p className="muted">此版本使用自动分块。下方参数用于预览和保存新版本。</p>}
    <SegmentEditor files={[file]} kb={kb.id} mode={mode} rules={rules}
      setRules={value => {setRules(value); setKey(crypto.randomUUID());}}
      setMode={value => {setMode(value); setKey(crypto.randomUUID());}}>
      <QueryNotice loading={profiles.loading} error={profiles.error} />
      {profiles.data && <Form component={false} disabled layout="vertical"
        key={[kb.embedding_model_id, kb.rerank_model_id, latest?.id].join(':')}
        initialValues={{...kb, retrieval_defaults:latest ?? {mode:'keyword',limit:5,max_rounds:1,rerank:false}}}>
        <IndexFields kb={kb.id} locked settingsLink={<span>模型与检索参数可在 <EditKnowledgeBase kb={kb} link /> 中修改。</span>} />
      </Form>}
      <ErrorNotice error={action.error} />
      <footer className="segment-actions"><Button type="primary" htmlType="submit" loading={action.busy}>保存并处理</Button>
        <Button onClick={onClose}>取消</Button></footer>
    </SegmentEditor>
  </Form>;
}
