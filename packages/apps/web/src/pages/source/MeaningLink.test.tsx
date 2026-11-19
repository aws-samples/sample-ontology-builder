import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { DraftProvider } from './DraftContext';
import { draftKey } from './knowledge-draft';
import { MeaningLinkButton, MeaningList } from './MeaningLink';

afterEach(() => localStorage.clear());

const snapshot = {
  version: 3,
  base_language: 'ko',
  tables: [{ id: 'dw.visits', name: 'visits', label: '방문', columns: [] }],
  metrics: [
    { id: 'dw.visits.return_rate', label: '재방문율', table: 'dw.visits' },
    { id: 'dw.visits.revisit', label: 'Return Visit Rate', table: 'dw.visits' },
    { id: 'dw.visits.linked', label: '재방문 비율', table: 'dw.visits', meaning_id: 'meaning_1' },
  ],
  terms: [{ term: '청솔지표', meaning: '재방문율의 사내 이름', refers: [], synonyms: [] }],
  concepts: [],
  meanings: [
    {
      id: 'meaning_1',
      labels: { ko: '재방문 지표' },
      definition: '',
      decision: { decided_by: 'alice', decided_at: '2026-11-01T00:00:00Z', evidence: ['정의서'] },
    },
  ],
} as unknown as KnowledgeSnapshot;

const wrap = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        {ui}
      </DraftProvider>
    </QueryClientProvider>,
  );

const drafted = () => JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;

test('items found by name are linked as one meaning, with its name and what it rests on', async () => {
  const user = userEvent.setup();
  wrap(<MeaningLinkButton snapshot={snapshot} />);
  await user.click(screen.getByRole('button', { name: '같은 뜻 묶기' }));
  const find = screen.getByLabelText('찾기');
  await user.type(find, '재방문');
  // One linked to another meaning already is shown but not chosen.
  expect(screen.getByRole('button', { name: /재방문 비율/ })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: /지표 재방문율/ }));
  await user.clear(find);
  await user.type(find, '청솔');
  await user.click(screen.getByRole('button', { name: /용어 청솔지표/ }));
  await user.type(screen.getByLabelText('대표 이름'), '재방문율');
  await user.type(screen.getByLabelText('근거'), '운영 지표 정의서 3장');
  await user.click(screen.getByRole('button', { name: '변경에 담기' }));
  expect(drafted()).toEqual([
    expect.objectContaining({
      kind: 'meaning.link',
      meaning: 'new',
      labels: { ko: '재방문율' },
      metrics: ['dw.visits.return_rate'],
      terms: ['청솔지표'],
      concepts: [],
      evidence: ['운영 지표 정의서 3장'],
      decided_by: '',
    }),
  ]);
});

test('a link needs two items, a name and its evidence', async () => {
  const user = userEvent.setup();
  wrap(<MeaningLinkButton snapshot={snapshot} />);
  await user.click(screen.getByRole('button', { name: '같은 뜻 묶기' }));
  await user.type(screen.getByLabelText('찾기'), '재방문율');
  await user.click(screen.getByRole('button', { name: /지표 재방문율/ }));
  await user.type(screen.getByLabelText('대표 이름'), '재방문율');
  await user.type(screen.getByLabelText('근거'), '정의서');
  expect(screen.getByRole('button', { name: '변경에 담기' })).toBeDisabled();
});

test('a linked meaning lists its items, and one can be taken out', async () => {
  const user = userEvent.setup();
  wrap(<MeaningList snapshot={snapshot} />);
  expect(screen.getByText('재방문 지표')).toBeInTheDocument();
  expect(screen.getByText('근거: 정의서')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '재방문 비율을(를) 이 묶음에서 빼기' }));
  expect(drafted()).toEqual([
    {
      kind: 'meaning.unlink',
      meaning: 'meaning_1',
      metrics: ['dw.visits.linked'],
      terms: [],
      concepts: [],
    },
  ]);
});
