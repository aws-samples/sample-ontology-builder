import { afterEach, expect, test, vi } from 'vitest';
import { advanceLive, type CalculationReadyEvent } from './agentProgress';
import { calculationPreviewAlive, observeCalculationPreview } from './calculation-preview-clock';
import { asShown, type Answer, type Question } from './questions';

const server = Date.parse('2026-11-05T01:00:00Z');
const iso = (offset: number) => new Date(server + offset).toISOString();
const answer: Answer = {
  status: 'answered',
  question: 'Count',
  spec: null,
  sql: 'SELECT 12',
  columns: ['Count'],
  rows: [['12']],
  notes: [],
  message: '',
  clarification: null,
  knowledge_version: 1,
  elapsed_ms: {},
  scanned_bytes: 0,
};

let sequence = 0;
function question(): Question {
  return {
    id: `preview-clock-${sequence++}`,
    conversation_id: 'conversation',
    status: 'running',
    asked_at: iso(-5000),
    finished_at: null,
    question: 'Count',
    answer: null,
    error: '',
    term_answer: null,
    knowledge_added: null,
    calculation_preview: {
      id: 'immutable-certificate',
      revision: 2,
      created_at: iso(0),
      observed_at: iso(5000),
      expires_at: iso(65000),
      answer,
    },
  };
}

afterEach(() => vi.restoreAllMocks());

test.each([-86_400_000, 86_400_000])(
  'REST receipt measures server TTL despite a browser clock offset of %d',
  (offset) => {
    vi.spyOn(Date, 'now').mockReturnValue(server + offset);
    vi.spyOn(performance, 'now').mockReturnValue(1000);
    const received = asShown(question());
    expect(calculationPreviewAlive(received, 1000)).toBe(true);
    expect(calculationPreviewAlive(received, 60999)).toBe(true);
    expect(calculationPreviewAlive(received, 61000)).toBe(false);
  },
);

test('a wall-clock change after receipt has no effect on expiration', () => {
  const received = question();
  observeCalculationPreview(received, 1000);
  vi.spyOn(Date, 'now').mockReturnValue(server - 30 * 86_400_000);
  expect(calculationPreviewAlive(received, 61000)).toBe(false);
  vi.mocked(Date.now).mockReturnValue(server + 30 * 86_400_000);
  expect(calculationPreviewAlive(received, 2000)).toBe(true);
});

test('old stream bytes replayed to a new observer never restart their lifetime', () => {
  const clock = vi.spyOn(performance, 'now').mockReturnValue(1000);
  const received = question();
  const event: CalculationReadyEvent = {
    type: 'calculation_ready',
    turn_id: 'turn',
    part_id: received.id,
    call_id: 'call',
    preview_id: received.calculation_preview!.id,
    ready_at: iso(0),
    elapsed_ms: 0,
    question: received,
  };
  advanceLive(undefined, event, Date.now());
  clock.mockReturnValue(50000);
  const replay = advanceLive(undefined, structuredClone(event), Date.now());
  expect(calculationPreviewAlive(replay.previews![0].question, 60999)).toBe(true);
  expect(calculationPreviewAlive(replay.previews![0].question, 61000)).toBe(false);
  clock.mockReturnValue(90000);
  advanceLive(undefined, structuredClone(event), Date.now());
  expect(calculationPreviewAlive(received, 90000)).toBe(false);
});

test('a reconnect with a fresh server observation preserves the original expiration', () => {
  const received = question();
  observeCalculationPreview(received, 1000);
  const fresh = structuredClone(received);
  fresh.calculation_preview!.observed_at = iso(35000);
  observeCalculationPreview(fresh, 31000);
  expect(calculationPreviewAlive(fresh, 60999)).toBe(true);
  expect(calculationPreviewAlive(fresh, 61000)).toBe(false);
});

test('rendering a cached value cannot establish a lifetime; missing or invalid clocks fail closed', () => {
  const received = question();
  expect(calculationPreviewAlive(received, 1)).toBe(false);
  for (const observed of [undefined, '', 'invalid', iso(-1000)]) {
    received.calculation_preview!.observed_at = observed;
    observeCalculationPreview(received, 1);
    expect(calculationPreviewAlive(received, 1)).toBe(false);
  }
});

test('the server has already observed an expired certificate', () => {
  const received = question();
  received.calculation_preview!.observed_at = iso(65001);
  observeCalculationPreview(received, 1000);
  expect(calculationPreviewAlive(received, 1000)).toBe(false);
});
