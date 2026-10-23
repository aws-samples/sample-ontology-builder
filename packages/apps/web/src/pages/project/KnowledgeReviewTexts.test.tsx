import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import { KnowledgeReviewInbox } from './KnowledgeReviewInbox';

vi.mock('../source/EvidenceReview', () => ({ EvidenceReview: () => null }));
vi.mock('../documents/DocumentDetail', () => ({ DocumentDetail: () => null }));
vi.mock('./KnowledgeReviewTools', () => ({ KnowledgeReviewTools: () => null }));
afterEach(async () => {
  vi.unstubAllGlobals();
  await act(() => i18n.changeLanguage('ko'));
});

// The words prepared when the proposal was registered (candidate_texts.view): English
// ready, Japanese still preparing.
const texts = (label: string, description = '') => ({
  base: 'ko',
  forms: { en: { label, description, synonyms: [] } },
  languages: { en: 'ready', ja: 'preparing' },
});
const item = {
  id: 'case-1',
  question: '활성 거래처: 어떤 정의와 적용 범위를 사용할까요?',
  target: '활성 거래처',
  revision: 1,
  state: 'open',
  candidates: 1,
  current_decision: '',
  texts: texts('Active vendor'),
};
const candidate = {
  id: 'candidate-1',
  label: '활성 거래처',
  status: 'open',
  semantic_revision: 1,
  support_revision: 1,
  supports: 1,
  contradictions: 0,
  case_revision: 1,
  value: { term: '활성 거래처', meaning: '최근 90일 안에 승인된 주문이 있는 거래처' },
  texts: texts('Active vendor', 'A vendor with an order approved in the last 90 days'),
};

test('the review list and detail read the kept words of the screen language; a switch asks nothing', async () => {
  const asked: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string) => {
      asked.push(raw);
      const url = new URL(raw, 'http://localhost');
      if (url.pathname.endsWith('/cases')) return Response.json({ items: [item], next: null });
      if (url.pathname.endsWith('/cases/case-1'))
        return Response.json({ case: item, candidates: [candidate], next: null });
      return Response.json({ items: [], next: null });
    }),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <KnowledgeReviewInbox projectId="p" canEdit />
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: /활성 거래처/ }));
  await screen.findByRole('radio', { name: candidate.value.meaning });
  const before = asked.length;

  await act(() => i18n.changeLanguage('en'));
  expect(await screen.findByRole('button', { name: /Active vendor/ })).toBeInTheDocument();
  expect(
    screen.getByRole('radio', { name: 'A vendor with an order approved in the last 90 days' }),
  ).toBeInTheDocument();
  expect(screen.getByRole('heading', { level: 3 })).toHaveTextContent('Active vendor');

  // Japanese is not prepared yet: the Korean words, said to be so.
  await act(() => i18n.changeLanguage('ja'));
  // The mark is part of the alternative's name: read with it, it says which words these are.
  expect(
    await screen.findByRole('radio', { name: new RegExp(candidate.value.meaning) }),
  ).toHaveAccessibleName(`${candidate.value.meaning}${i18n.t('common:textPreparing')}`);
  expect(screen.getAllByText(i18n.t('common:textPreparing')).length).toBeGreaterThan(0);

  // Switching languages read what was kept: no request was made for it.
  expect(asked.length).toBe(before);
});
