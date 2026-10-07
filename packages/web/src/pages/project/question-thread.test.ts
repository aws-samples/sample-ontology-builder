import i18n from '../../i18n';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { examples, onDeskOf, stoppableOf, threadOf } from './question-thread';

const q = (id: string, conversation_id: string, status = 'answered') =>
  ({ id, conversation_id, status, question: id }) as unknown as Question;

test('examples come from the valid metrics: two over time on event tables, one state', () => {
  const snapshot = {
    tables: [
      { id: 't.events', role: 'event' },
      { id: 't.state', role: 'snapshot' },
    ],
    metrics: [
      { label: 'Visits', table: 't.events', status: 'valid', time_column: 'at' },
      { label: 'Untimed', table: 't.events', status: 'valid', time_column: null },
      { label: 'Signups', table: 't.events', status: 'valid', time_column: 'at' },
      { label: 'Third', table: 't.events', status: 'valid', time_column: 'at' },
      { label: 'Draft', table: 't.state', status: 'proposed' },
      { label: 'Members', table: 't.state', status: 'valid' },
    ],
  } as unknown as KnowledgeSnapshot;
  expect(examples(snapshot)).toEqual([
    i18n.t('project:page.exampleLastMonth', { metric: 'Visits' }),
    i18n.t('project:page.exampleDaily', { metric: 'Signups' }),
    'Members',
  ]);
  expect(examples(undefined)).toEqual([]);
});

test('the question just sent is shown until the conversation read back holds it', () => {
  const read = [q('a', 'c1')];
  expect(threadOf(read, null, 'c1')).toEqual({ pending: null, thread: read });
  const sent = q('sending-1', '', 'running');
  expect(threadOf(read, sent, 'c1').thread).toEqual([...read, sent]);
  // Named by the API in the conversation open, it stays until the reading holds it.
  const named = q('b', 'c1', 'running');
  expect(threadOf(read, named, 'c1').pending).toBe(named);
  expect(threadOf([...read, named], named, 'c1').pending).toBeNull();
  // Sent in a new conversation, it stays while the address moves to the one made.
  expect(threadOf([], q('b', 'c2', 'running'), null).pending?.id).toBe('b');
  // Sent in another conversation than the one open, it is not this thread's.
  expect(threadOf(read, q('b', 'c2', 'running'), 'c1').pending).toBeNull();
});

test('the desk holds the one just asked, else the one picked, else the newest', () => {
  const answered = [q('a', 'c1'), q('b', 'c1'), q('c', 'c1')];
  expect(onDeskOf(answered, 'a', 'b')?.id).toBe('a');
  expect(onDeskOf(answered, 'x', 'b')?.id).toBe('b');
  expect(onDeskOf(answered, null, null)?.id).toBe('c');
  expect(onDeskOf([], null, null)).toBeUndefined();
});

test('only a running question the API has named may be stopped, where stopping is on', () => {
  const thread = [q('a', 'c1'), q('sending-1', '', 'running'), q('b', 'c1', 'running')];
  expect(stoppableOf(thread, true)?.id).toBe('b');
  expect(stoppableOf(thread.slice(0, 2), true)).toBeUndefined();
  expect(stoppableOf(thread, false)).toBeUndefined();
  expect(stoppableOf(thread, undefined)).toBeUndefined();
});
