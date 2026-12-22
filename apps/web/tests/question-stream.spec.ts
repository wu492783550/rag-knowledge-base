import { expect, test } from '@playwright/test';
import { readQuestionStream } from '../src/features/questions/stream';

function bytes(text: string) {
  const data = new TextEncoder().encode(text);
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const byte of data) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    },
  });
}

const start = 'event: start\r\ndata: {"trace_id":"trace","schema_version":1}\r\n\r\n';
test('reads split UTF-8, multiline data and CRLF frames', async () => {
  const tokens: string[] = [];
  await readQuestionStream(bytes(start + 'event: token\r\ndata: {\r\ndata: "text":"知识库"}\r\n\r\n'
    + 'event: done\ndata: {"status":"answered","trace_id":"trace","evidence_ids":["g.c"]}\n\n'), event => {
    if (event.kind === 'token') tokens.push(event.text);
  });
  expect(tokens).toEqual(['知识库']);
});

test('answered stream requires the complete evidence list for revalidation', async () => {
  await expect(readQuestionStream(bytes(start + 'event: done\ndata: {"status":"answered"}\n\n'), () => {})).rejects.toThrow();
});

test('reads a customer reply from a no-evidence completion', async () => {
  const reply = '我这边暂时没查到休闲服的在售信息。';
  const replies: (string | undefined)[] = [];
  await readQuestionStream(bytes(start + `event: done\ndata: ${JSON.stringify({ status: 'no_evidence', reply })}\n\n`), event => {
    if (event.kind === 'done' && event.status === 'no_evidence') replies.push(event.reply);
  });
  expect(replies).toEqual([reply]);
});

test('EOF or an unterminated done frame cannot complete a question', async () => {
  for (const suffix of ['', 'event: done\ndata: {"status":"answered","trace_id":"trace"}\n']) {
    await expect(readQuestionStream(bytes(start + suffix), () => {})).rejects.toThrow();
  }
});
