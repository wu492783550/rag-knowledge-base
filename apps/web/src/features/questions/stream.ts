import { hasNoSearchableDocuments, type RetrievalSummary } from '../knowledge/RetrievalProfiles';

export type QuestionCitation = {
  number: number;
  citation_id: string;
  filename: string;
  version_id: string;
};

type QuestionEvent =
  | { kind: 'start'; traceId: string; retrieval?: RetrievalSummary }
  | { kind: 'token'; text: string }
  | { kind: 'citation'; citation: QuestionCitation }
  | { kind: 'done'; status: 'answered'; evidenceIds: string[]; retrieval?: RetrievalSummary; turnId?: string }
  | { kind: 'done'; status: 'no_evidence'; reply?: string; evidenceIds?: string[]; retrieval?: RetrievalSummary; turnId?: string }
  | { kind: 'error'; code: string; traceId: string };

function isMode(value: unknown): value is RetrievalSummary['mode'] {
  return value === 'keyword' || value === 'dense' || value === 'hybrid';
}

function parseRetrieval(payload: object): RetrievalSummary | undefined {
  if (!('retrieval' in payload) || payload.retrieval == null) return;
  const summary = payload.retrieval;
  if (typeof summary === 'object' && 'mode' in summary && isMode(summary.mode)
    && 'effective_mode' in summary && isMode(summary.effective_mode)
    && 'rerank_status' in summary && (summary.rerank_status === 'applied' || summary.rerank_status === 'skipped'
      || summary.rerank_status === 'unavailable')
    && 'rounds' in summary && typeof summary.rounds === 'number' && Number.isSafeInteger(summary.rounds)) {
    return { mode: summary.mode, effective_mode: summary.effective_mode, rerank_status: summary.rerank_status,
      rounds: summary.rounds, noSearchableDocuments: 'execution' in summary && hasNoSearchableDocuments(summary.execution),
      limit: 'limit' in summary && typeof summary.limit === 'number' ? summary.limit : undefined,
      max_rounds: 'max_rounds' in summary && typeof summary.max_rounds === 'number' ? summary.max_rounds : undefined };
  }
  throw new Error('Invalid retrieval metadata');
}

function parseFrame(frame: string): QuestionEvent | undefined {
  let kind = '';
  const data: string[] = [];
  for (const line of frame.split('\n')) {
    const colon = line.indexOf(':');
    const field = colon < 0 ? line : line.slice(0, colon);
    const value = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '');
    if (field === 'event') kind = value;
    if (field === 'data') data.push(value);
  }
  if (!data.length) return;
  const payload: unknown = JSON.parse(data.join('\n'));
  if (typeof payload === 'object' && payload !== null) {
    if (kind === 'start' && 'schema_version' in payload && payload.schema_version === 1
        && 'trace_id' in payload && typeof payload.trace_id === 'string') {
      return { kind, traceId: payload.trace_id, retrieval: parseRetrieval(payload) };
    }
    if (kind === 'token' && 'text' in payload && typeof payload.text === 'string') return { kind, text: payload.text };
    if (kind === 'citation' && 'number' in payload && typeof payload.number === 'number'
        && Number.isSafeInteger(payload.number) && payload.number > 0
        && 'citation_id' in payload && typeof payload.citation_id === 'string'
        && 'filename' in payload && typeof payload.filename === 'string'
        && 'version_id' in payload && typeof payload.version_id === 'string') {
      return { kind, citation: {
        number: payload.number, citation_id: payload.citation_id, filename: payload.filename, version_id: payload.version_id,
      } };
    }
    if (kind === 'done' && 'status' in payload) {
      const turn = 'turn_id' in payload && typeof payload.turn_id === 'string' ? { turnId: payload.turn_id } : {};
      if (payload.status === 'no_evidence') return {
        kind, status: payload.status, retrieval: parseRetrieval(payload), ...turn,
        reply: 'reply' in payload && typeof payload.reply === 'string' ? payload.reply : undefined,
        evidenceIds: 'evidence_ids' in payload && Array.isArray(payload.evidence_ids)
          && payload.evidence_ids.every((id: unknown) => typeof id === 'string') ? payload.evidence_ids : undefined,
      };
      if (payload.status === 'answered' && 'evidence_ids' in payload && Array.isArray(payload.evidence_ids)
          && payload.evidence_ids.length > 0 && payload.evidence_ids.every((id: unknown) => typeof id === 'string' && id.length > 0)) {
        return { kind, status: payload.status, evidenceIds: payload.evidence_ids, retrieval: parseRetrieval(payload), ...turn };
      }
    }
    if (kind === 'error' && 'code' in payload && typeof payload.code === 'string'
        && 'trace_id' in payload && typeof payload.trace_id === 'string') return { kind, code: payload.code, traceId: payload.trace_id };
  }
  throw new Error('Invalid question event');
}

export async function readQuestionStream(stream: ReadableStream<Uint8Array>, receive: (event: QuestionEvent) => void) {
  const reader = stream.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let buffer = '';
  let pendingCR = false;
  let started = false;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      let text = decoder.decode(value, { stream: !done });
      if (pendingCR) text = '\r' + text;
      pendingCR = !done && text.endsWith('\r');
      if (pendingCR) text = text.slice(0, -1);
      buffer += text.replace(/\r\n?/g, '\n');
      let boundary: number;
      while ((boundary = buffer.indexOf('\n\n')) >= 0) {
        const event = parseFrame(buffer.slice(0, boundary));
        buffer = buffer.slice(boundary + 2);
        if (!event) continue;
        if (event.kind === 'start' ? started : !started) throw new Error('Unexpected question event');
        started = true;
        receive(event);
        if (event.kind === 'done' || event.kind === 'error') return;
      }
      if (done) throw new Error('Incomplete question stream');
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
