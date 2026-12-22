import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { navigate, useRoute } from '../../app/route';
import { Alert, Button, Card, Form, Input, InputNumber, Modal, Pagination, Popover, Select, Space, Typography } from 'antd';
import { api, ApiError, dataOf } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { messages as t } from '../../shared/messages';
import { ErrorNotice, isDenied, QueryNotice, useQuery } from '../../shared/requests';
import { ChunkContent, chunkLocation } from '../knowledge/DocumentPanel';
import { useKnowledgeBases } from '../knowledge/KnowledgeBaseSelector';
import { hasNoSearchableDocuments, useEmptyLibrary, RetrievalProfiles, RetrievalResult, useRetrievalProfiles, type RetrievalSummary } from '../knowledge/RetrievalProfiles';
import { labels as l } from '../knowledge/labels';
import { readQuestionStream, type QuestionCitation } from './stream';

const q = t.questions;
const conversationsPath = '/api/v1/knowledge-bases/{kb_id}/conversations';
const turnsPath = '/api/v1/knowledge-bases/{kb_id}/conversations/{conversation_id}/turns';
const PAGE_SIZE = 20;
type Status = 'idle' | 'streaming' | 'answered' | 'no_evidence' | 'cancelled' | 'interrupted' | 'error' | 'source_unavailable';
type RetrievalControls = components['schemas']['RetrievalControls'];
type Answer = {
  status: Status;
  text: string;
  citations: QuestionCitation[];
  evidenceIds: string[];
  retrieval?: RetrievalSummary;
  candidateRounds?: components['schemas']['CandidateRound'][];
  traceId?: string;
  error?: unknown;
};
const empty: Answer = { status: 'idle', text: '', citations: [], evidenceIds: [] };

async function loadCitation(kb: string, id: string, signal: AbortSignal) {
  return dataOf(await api.GET('/api/v1/knowledge-bases/{kb_id}/citations/{citation_id}', {
    signal, params: { path: { kb_id: kb, citation_id: id } },
  }));
}

export default function QuestionsPage() {
  const { kb, list } = useKnowledgeBases();
  const { kb: routeKb, conversation } = useRoute();
  const [page, setPage] = useState(1);
  const [draft, setDraft] = useState(0);
  const [question, setQuestion] = useState('');
  const history = useQuery(async signal => dataOf(await api.GET('/api/v1/question-conversations', {
    signal, params: { query: { offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE } },
  })), [page], true);

  const chooseLibrary = (id?: string) => {
    if (conversation || routeKb === (id ?? null)) return;
    navigate({ kb: id });
  };
  const libraries = (busy: boolean) => <div className="question-library">
    {conversation && kb ? <span className="question-library-name">{q.conversationLibrary} · {kb.name}</span> : <Select
      aria-label={kb ? q.changeKnowledgeBase : q.addKnowledgeBase}
      placeholder={`＋ ${q.addKnowledgeBase}`}
      value={kb?.id}
      loading={list.loading}
      disabled={busy || list.loading || !list.data}
      allowClear
      showSearch
      optionFilterProp="label"
      notFoundContent={l.noKB}
      options={list.data?.map(item => ({ value: item.id, label: item.name }))}
      onChange={chooseLibrary}
    />}
    {list.error != null && <Button size="small" onClick={list.refresh}>{t.retry}</Button>}
  </div>;

  return <div className="question-workspace">
    {kb ? <QuestionPanel key={conversation ?? `${kb.id}-draft-${draft}`} kb={kb.id} kbName={kb.name}
      maintain={kb.capabilities?.includes('knowledge.maintain') ?? false}
      question={question} setQuestion={setQuestion} libraries={libraries} conversation={conversation} onSaved={id => {
        if (conversation !== id) navigate({ conversation: id });
        if (page !== 1) setPage(1); else history.refresh();
      }} /> : <div className="question-thread">
      <header className="question-header"><Typography.Title level={2}>{q.title}</Typography.Title></header>
      <div className="question-messages question-empty">
        <ErrorNotice error={list.error} />
        {list.error == null && <p>{list.data?.length === 0 ? l.noKB : q.chooseKnowledgeBase}</p>}
      </div>
      <QuestionComposer question={question} setQuestion={setQuestion} libraries={libraries(false)}
        inputDisabled={Boolean(routeKb && list.loading)} />
    </div>}
    <aside className="question-history" aria-label={q.history}>
      <div className="question-history-header">
        <Typography.Title level={3}>{q.history}</Typography.Title>
        <Button type="primary" onClick={() => {
          setDraft(value => value + 1);
          setQuestion('');
          navigate({ conversation: undefined });
        }}>{q.newConversation}</Button>
      </div>
      <div className="question-history-scroll">
        <QueryNotice loading={history.loading} error={history.error} />
        {history.data?.total === 0 && <p className="muted">{q.emptyHistory}</p>}
        <ul className="conversation-list">
          {history.data?.items.map(item => <li key={item.id}>
            <button type="button" aria-current={item.id === conversation && item.kb_id === kb?.id ? 'true' : undefined}
              onClick={() => {
                if (item.id === conversation && item.kb_id === kb?.id) return;
                setQuestion('');
                navigate({ kb: item.kb_id, conversation: item.id });
              }}>
              <strong>{item.title}</strong>
              <span className="conversation-library">{item.kb_name}</span>
              <time dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleString()}</time>
            </button>
          </li>)}
        </ul>
      </div>
      {!!history.data && history.data.total > PAGE_SIZE &&
        <Pagination size="small" simple current={page} total={history.data.total}
          pageSize={PAGE_SIZE} onChange={setPage} />}
    </aside>
  </div>;
}

function QuestionPanel({ kb, kbName, maintain, conversation, onSaved, question, setQuestion, libraries }: {
  kb: string; kbName: string; maintain: boolean; conversation: string | null; onSaved: (id: string) => void;
  question: string; setQuestion: (value: string) => void; libraries: (busy: boolean) => ReactNode;
}) {
  const [submitted, setSubmitted] = useState('');
  const [answer, setAnswer] = useState<Answer>(empty);
  const [selected, setSelected] = useState<{ citation: QuestionCitation; turnId?: string; candidate?: boolean }>();
  const [overrides, setOverrides] = useState<RetrievalControls>({});
  const profiles = useRetrievalProfiles(kb);
  const profile = profiles.profileId ? profiles.data?.items.find(item => item.id === profiles.profileId) : profiles.data?.items[0];
  const hasOverrides = overrides.limit != null || overrides.max_rounds != null;
  const active = useRef<AbortController | undefined>(undefined);
  const draftConversation = useRef<string | null>(conversation);
  const [page, setPage] = useState(1);
  const turns = useQuery(async signal => conversation ? dataOf(await api.GET(turnsPath, {
    signal, params: { path: { kb_id: kb, conversation_id: conversation },
      query: { offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE } },
  })) : undefined, [kb, conversation, page], Boolean(conversation));
  useEffect(() => () => active.current?.abort(), []);

  const revoke = useCallback((error: unknown) => {
    active.current?.abort();
    active.current = undefined;
    setSelected(undefined);
    if (conversation) turns.refresh();
    setAnswer(previous => ({ ...empty, status: 'error', error, traceId: previous.traceId }));
  }, [conversation, turns.refresh]);

  const hiddenSelection = selected?.turnId !== undefined && (
    !!turns.error || !!turns.data?.items.some(item =>
      item.id === selected.turnId && (item.status === 'source_unavailable' ||
        (selected.candidate && !item.candidate_rounds?.some(round =>
          round.items.some(candidate => candidate.citation_id === selected.citation.citation_id))))));
  useEffect(() => { if (hiddenSelection) setSelected(undefined); }, [hiddenSelection]);

  // An uncited passage can also influence the answer.
  useEffect(() => {
    if (!answer.evidenceIds.length) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function check() {
      try {
        await api.POST('/api/v1/knowledge-bases/{kb_id}/questions/evidence-check', {
          signal: controller.signal, params: { path: { kb_id: kb } },
          body: { evidence_ids: answer.evidenceIds },
        });
      } catch (error) {
        if (!controller.signal.aborted && isDenied(error)) { revoke(error); return; }
      }
      if (!controller.signal.aborted) timer = setTimeout(() => void check(), 10000);
    }
    void check();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [kb, answer.status, answer.evidenceIds, revoke]);

  async function ask() {
    if (!profiles.data || !question.trim() || active.current || turns.error) return;
    const controller = new AbortController();
    active.current = controller;
    setSelected(undefined);
    setSubmitted(question.trim());
    setAnswer({ ...empty, status: 'streaming' });
    try {
      if (!draftConversation.current) {
        const item = dataOf(await api.POST(conversationsPath, {
          signal: controller.signal, params: { path: { kb_id: kb } },
        }));
        draftConversation.current = item.id;
      }
      const conversationId = draftConversation.current;
      const result = await api.POST('/api/v1/knowledge-bases/{kb_id}/questions', {
        signal: controller.signal, params: { path: { kb_id: kb } },
        body: { question: question.trim(), conversation_id: conversationId,
          ...(hasOverrides ? { retrieval_overrides: overrides } : {}),
          ...(profiles.profileId ? { profile_id: profiles.profileId } : {}) }, parseAs: 'stream',
      });
      if (!result.response.body) throw new Error('Missing question stream');
      let saved = false;
      await readQuestionStream(result.response.body, event => {
        if (controller.signal.aborted) return;
        if (event.kind === 'error' && event.code === 'unauthorized') {
          window.dispatchEvent(new Event('session-expired'));
          return;
        }
        if (event.kind === 'done' && event.turnId) { saved = true; return; }
        setAnswer(previous => {
          switch (event.kind) {
            case 'start': return { ...previous, traceId: event.traceId, retrieval: event.retrieval };
            case 'token': return { ...previous, text: previous.text + event.text };
            case 'citation': return { ...previous, citations: [...previous.citations, event.citation] };
            case 'done': return {
              ...(event.status === 'answered' ? previous : { ...empty, text: event.reply ?? '' }),
              evidenceIds: event.evidenceIds ?? [],
              status: event.status, traceId: previous.traceId, retrieval: event.retrieval ?? previous.retrieval,
            };
            case 'error': return { ...empty, status: 'error', traceId: event.traceId, error: new ApiError(0, undefined, event.code) };
          }
        });
      });
      if (saved && !controller.signal.aborted) {
        setAnswer(empty);
        setOverrides({});
        setQuestion('');
        if (page !== 1) setPage(1); else turns.refresh();
        onSaved(conversationId);
      }
    } catch (error) {
      if (!controller.signal.aborted) setAnswer(previous => error instanceof ApiError
        ? { ...empty, status: 'error', error } : { ...empty, status: 'interrupted', traceId: previous.traceId });
    } finally {
      if (active.current === controller) active.current = undefined;
    }
  }

  const busy = answer.status === 'streaming';
  const messages = useRef<HTMLDivElement>(null);
  const topTurn = turns.data?.items[0]?.id;
  useEffect(() => {
    if (page === 1 && messages.current) messages.current.scrollTop = messages.current.scrollHeight;
  }, [topTurn, page, busy]);
  return <div className="question-thread">
    <header className="question-header">
      <Typography.Title level={2}>{q.title}</Typography.Title>
      <p className="question-scope">{q.searchScope} · <strong>{kbName}</strong></p>
      <RetrievalProfiles profiles={{ ...profiles, select: id => {
        setOverrides({});
        profiles.select(id);
      } }} mode="keyword" rerank={false} disabled={busy} />
    </header>
    <div ref={messages} className="question-messages">
    {conversation && <QueryNotice loading={turns.loading} error={turns.error} />}
    {!conversation && answer.status === 'idle' && <div className="question-empty"><p>{q.readyToAsk}</p></div>}
    {!!turns.data && turns.data.total > PAGE_SIZE && <Space className="question-turn-pagination">
      <Button disabled={page * PAGE_SIZE >= turns.data.total}
        onClick={() => { setSelected(undefined); setPage(page + 1); }}>{q.historyOlder}</Button>
      <Button disabled={page === 1}
        onClick={() => { setSelected(undefined); setPage(page - 1); }}>{q.historyNewer}</Button>
    </Space>}
    {turns.data?.items.slice().reverse().map(turn => <AnswerCard key={turn.id} question={turn.question}
      answer={{ status: turn.status, text: turn.answer ?? '', citations: turn.citations, evidenceIds: [],
        retrieval: turn.retrieval ? { ...turn.retrieval,
          noSearchableDocuments: hasNoSearchableDocuments(turn.retrieval.execution) } : undefined,
        candidateRounds: turn.candidate_rounds,
        traceId: turn.trace_id }}
      onCitation={(citation, candidate) => setSelected({ citation, candidate, turnId: turn.id })}
      kb={kb} kbName={kbName} maintain={maintain} />)}
    {answer.status !== 'idle' && <AnswerCard question={submitted} answer={answer}
      onCitation={citation => setSelected({ citation })} kb={kb} kbName={kbName} maintain={maintain} />}
    </div>
    <QuestionComposer question={question} setQuestion={setQuestion} libraries={libraries(busy)}
      controls={profiles.data && <Popover trigger="click" title={q.retrievalControls} content={
        <Space direction="vertical" size="small">
          <Typography.Text type="secondary">{q.retrievalControlsHint}</Typography.Text>
          <Space>
            <label htmlFor="question-limit">{l.retrievalLimit}</label>
            <InputNumber id="question-limit" min={1} max={20} precision={0} disabled={busy}
              value={overrides.limit ?? null} placeholder={String(profile?.limit ?? 5)}
              onChange={limit => setOverrides(values => ({ ...values, limit }))} />
          </Space>
          <Space>
            <label htmlFor="question-rounds">{l.maxRounds}</label>
            <InputNumber id="question-rounds" min={1} max={2} precision={0} disabled={busy}
              value={overrides.max_rounds ?? null} placeholder={String(profile?.max_rounds ?? 1)}
              onChange={max_rounds => setOverrides(values => ({ ...values, max_rounds }))} />
          </Space>
        </Space>
      }>
        <Button disabled={busy}>{q.retrievalControls}{hasOverrides ? ` · Top-K ${overrides.limit ?? profile?.limit ?? 5} / ${overrides.max_rounds ?? profile?.max_rounds ?? 1} 轮` : ''}</Button>
      </Popover>}
      canAsk={!!profiles.data && !turns.error} busy={busy} submit={() => void ask()} cancel={() => {
        active.current?.abort(); active.current = undefined;
        setAnswer(previous => ({ ...empty, status: 'cancelled', traceId: previous.traceId }));
      }} />
    {selected && !hiddenSelection && <CitationPreview key={selected.citation.citation_id} kb={kb} citation={selected.citation}
      close={() => setSelected(undefined)} onDenied={revoke} />}
  </div>;
}

function QuestionComposer({ question, setQuestion, libraries, controls, canAsk, busy, inputDisabled, submit, cancel }: {
  question: string; setQuestion: (value: string) => void; libraries: ReactNode;
  controls?: ReactNode;
  canAsk?: boolean; busy?: boolean; inputDisabled?: boolean; submit?: () => void; cancel?: () => void;
}) {
  return <Form className="question-composer" onFinish={submit}>
    <Input.TextArea aria-label={q.question} placeholder={q.composerPlaceholder} value={question}
      maxLength={4096} rows={3} onChange={event => setQuestion(event.target.value)} disabled={busy || inputDisabled} />
    <div className="question-composer-toolbar">
      {libraries}
      <Space wrap>
        {controls}
        {busy && <Button onClick={cancel}>{t.cancel}</Button>}
        <Button type="primary" htmlType="submit" disabled={busy || !canAsk || !question.trim()}>{q.ask}</Button>
      </Space>
    </div>
  </Form>;
}

function AnswerCard({ question, answer, onCitation, kb, kbName, maintain }: {
  question: string; answer: Answer; onCitation: (citation: QuestionCitation, candidate?: boolean) => void;
  kb: string; kbName: string; maintain: boolean;
}) {
  const emptyLibrary = useEmptyLibrary(kb, maintain && answer.status === 'no_evidence' && !answer.retrieval?.noSearchableDocuments);
  return <Card size="small">
      <Typography.Paragraph><strong>{q.question}</strong> · {question}</Typography.Paragraph>
      <div role="status">
        {answer.status === 'streaming' && q.streaming}
        {answer.status === 'cancelled' && q.cancelled}
        {answer.status === 'source_unavailable' && q.historyUnavailable}
        {answer.status === 'no_evidence' && (answer.text || q.noEvidence)}
      </div>
      {maintain && answer.status === 'no_evidence' && (emptyLibrary || answer.retrieval?.noSearchableDocuments) &&
        <><Typography.Paragraph type="secondary">{q.noSearchableDocuments}</Typography.Paragraph>
          <Button type="link" onClick={() => navigate({ view: 'files', kb, page: undefined,
            versionPage: undefined, chunkPage: undefined })}>{l.managePublication}</Button></>}
      {answer.status === 'interrupted' && <Alert role="alert" type="warning" message={q.interrupted} />}
      <ErrorNotice error={answer.error} />
      {answer.retrieval && <p className="question-scope">{q.searchScope} · {kbName}</p>}
      <RetrievalResult value={answer.retrieval} />
      {answer.text && answer.status !== 'no_evidence' && <pre className="chunk-text">{answer.text.split(/(\[\d+\])/g).map((part, index) => {
        const citation = answer.status === 'answered' && /^\[\d+\]$/.test(part)
          ? answer.citations.find(item => item.number === Number(part.slice(1, -1))) : undefined;
        return citation ? <Button key={index} type="link" size="small" aria-label={`${q.citations} ${part}`}
          onClick={() => onCitation(citation)}>{part}</Button> : part;
      })}</pre>}
      {answer.status === 'answered' && !!answer.citations.length && <section aria-label={q.citations}>
        <Typography.Title level={4}>{q.citations}</Typography.Title>
        <Space wrap>{answer.citations.map(item => <Button key={item.citation_id}
          onClick={() => onCitation(item)}>[{item.number}] {item.filename}</Button>)}</Space>
      </section>}
      {maintain && !!answer.candidateRounds?.length && <details>
        <summary>{q.candidateRounds}</summary>
        {answer.candidateRounds.map(round => <section key={round.number}>
          <Typography.Text strong>{q.candidateRound(round.number)} · {round.items.length} 条</Typography.Text>
          {round.items.length === 0 ? <p>{q.candidateEmpty}</p> : <ol>
            {round.items.map(item => <li key={item.citation_id} value={item.number}>
              <Button type="link" onClick={() => onCitation(item, true)}>{item.filename}</Button>
              <Typography.Text type="secondary">{q.relevanceScore} {Number(item.score.toPrecision(4))}</Typography.Text>
            </li>)}
          </ol>}
        </section>)}
      </details>}
      {answer.traceId && <Typography.Paragraph type="secondary">{t.trace} · {answer.traceId}</Typography.Paragraph>}
  </Card>;
}

function CitationPreview({ kb, citation, close, onDenied }: {
  kb: string; citation: QuestionCitation; close: () => void; onDenied: (error: unknown) => void;
}) {
  const source = useQuery(signal => loadCitation(kb, citation.citation_id, signal), [kb, citation.citation_id], true);
  useEffect(() => { if (isDenied(source.error)) onDenied(source.error); }, [source.error, onDenied]);
  return <Modal open width={920} title={t.documentPreview} onCancel={close} footer={null}>
    <QueryNotice loading={source.loading} error={source.error} />
    {source.data && <>
      <Typography.Title level={4}>{source.data.filename}</Typography.Title>
      <Typography.Paragraph>{t.version} · {citation.version_id}</Typography.Paragraph>
      <Typography.Paragraph>{chunkLocation(source.data.chunk) || l.sourceWithoutPosition}</Typography.Paragraph>
      <ChunkContent row={source.data.chunk} />
    </>}
  </Modal>;
}
