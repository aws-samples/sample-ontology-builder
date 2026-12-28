import type { Page } from '@playwright/test';
import { routeRuntime } from './runtime';
import { agentChatOn, showcase } from './showcase';

const asked_at = '2026-09-28T10:00:00Z';
const finished_at = '2026-09-28T10:00:24Z';

export type OneAnswer = {
  question: string;
  /** The reply's words, as the model writes them. */
  message: string;
  columns: string[];
  types: string[];
  readings?: string[];
  rows: (string | null)[][];
  /** How many of the columns, from the last, are figures. */
  figures: number;
  /** More of the result's own answer. */
  more?: Record<string, unknown>;
};

/** A finished conversation of one question, opened: its reply in words, and one result. */
export async function oneAnswer(page: Page, id: string, given: OneAnswer) {
  const { question, message, columns, types, readings, rows, figures, more } = given;
  const shared = {
    conversation_id: 'c1',
    question,
    asked_at,
    finished_at,
    error: '',
    term_answer: null,
    knowledge_added: null,
  };
  const answer = {
    question,
    engine: 'queryspec',
    fallthrough: [],
    notes: [],
    message: '',
    clarification: null,
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
  const reply = {
    ...shared,
    id: 'turn-1',
    status: 'chat',
    parts: ['result-1'],
    answer: { ...answer, status: 'chat', spec: null, sql: '', columns: [], rows: [], message },
  };
  const first = columns.length - figures;
  const result = {
    ...shared,
    id: 'result-1',
    agent_turn_id: 'turn-1',
    status: 'answered',
    answer: {
      ...answer,
      status: 'answered',
      sql: 'SELECT 1',
      spec: {
        measures: columns.slice(first).map((label) => ({ metric: null, label, divide_by: null })),
        dimensions: columns.slice(0, first).map((label) => ({
          table: 'shop.orders',
          column: 'channel',
          label,
          time_grain: null,
        })),
        period: { start: '2026-08-01', end: '2026-08-31' },
        reason: '',
      },
      columns,
      column_types: types,
      column_readings: readings ?? columns.map(() => ''),
      rows,
      ...more,
    },
  };
  const turn = {
    id: 'turn-1',
    conversation_id: 'c1',
    status: 'completed',
    cancel_requested: false,
    created_at: asked_at,
    finished_at,
    model_id: 'claude',
    calls: [{ id: 'call-1', name: 'ask', status: 'completed', elapsed_ms: 900 }],
    question_ids: ['result-1'],
    model_calls: 2,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    revision: 2,
  };
  await showcase(page, id);
  await agentChatOn(page, id);
  await routeRuntime(page, (route) => route.abort());
  const at = (path: string) => `**/api/projects/${id}/chat/conversations${path}`;
  await page.route(at(''), (route) =>
    route.fulfill({
      json: {
        conversations: [
          { id: 'c1', title: question, created_at: asked_at, updated_at: finished_at },
        ],
      },
    }),
  );
  await page.route(at('/c1/questions'), (route) =>
    route.fulfill({ json: { questions: [reply, result] } }),
  );
  await page.route(at('/c1/turns'), (route) => route.fulfill({ json: { turns: [turn] } }));
  await page.goto(`/projects/${id}?conversation=c1`);
}
