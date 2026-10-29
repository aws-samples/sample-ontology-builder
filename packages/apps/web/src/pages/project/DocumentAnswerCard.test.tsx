import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { AgentTurn, DocumentPassage } from '../../lib/agentChat';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { AnswerCard } from './AnswerCard';
import { excerpt } from './DocumentAnswerCard';

const passage = (over: Partial<DocumentPassage>): DocumentPassage => ({
  document_id: 'guide',
  document_name: 'Setup guide.pdf',
  collection_id: '',
  path: '',
  section: 'Enrollment',
  page: null,
  segment: 2,
  last_modified: '2026-09-30T00:00:00Z',
  text: 'A license must be issued before a device is enrolled.',
  source_url: '',
  uri: 'knoria://projects/p/documents/guide/revisions/r/segments/2',
  via: 'get_document_evidence',
  ...over,
});

const question: Question = {
  id: 'turn-1',
  conversation_id: 'c1',
  question: 'What comes before enrollment?',
  asked_at: '2026-10-28T00:00:00Z',
  finished_at: '2026-10-28T00:00:09Z',
  status: 'chat',
  answer: {
    question: 'What comes before enrollment?',
    status: 'chat',
    spec: null,
    sql: '',
    columns: [],
    rows: [],
    notes: [],
    message: '**자료 기준**\nThe license comes first.',
    clarification: null,
    knowledge_version: 3,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
  error: '',
  term_answer: null,
  knowledge_added: null,
  remembered: [],
};

const turn = (over: Partial<AgentTurn>): AgentTurn => ({
  id: 'turn-1',
  conversation_id: 'c1',
  status: 'completed',
  cancel_requested: false,
  created_at: '2026-10-28T00:00:00Z',
  finished_at: '2026-10-28T00:00:09Z',
  model_id: 'model',
  calls: [{ id: 'a', name: 'get_document_evidence', status: 'completed', elapsed_ms: 10 }],
  question_ids: [],
  model_calls: 2,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
  document_evidence: [
    passage({}),
    passage({
      document_id: 'site',
      document_name: 'Enrollment page',
      section: '',
      segment: 0,
      source_url: 'https://docs.example.com/enroll',
      text: 'Enrollment needs an active license. '.repeat(20),
      via: 'search_documents',
    }),
  ],
  ...over,
});

test('a document answer gets a card of the passages it cites, with their status and sources', async () => {
  const user = userEvent.setup();
  render(<AnswerCard question={question} agent={{ turn: turn({}) }} markdown />);
  const card = screen.getByRole('region', { name: '자료에서 찾은 답' });
  expect(within(card).getByText('자료 기준, 미승인')).toBeInTheDocument();
  expect(within(card).getByText('자료 2건에서 찾은 내용')).toBeInTheDocument();
  expect(within(card).getByText('Setup guide.pdf')).toBeInTheDocument();
  expect(within(card).getByText('Enrollment')).toBeInTheDocument();
  expect(within(card).getByText(passage({}).text)).toBeInTheDocument();
  // A web source opens its page; the long passage is cut to an excerpt in the card.
  const link = within(card).getByRole('link', { name: '원본 페이지 열기' });
  expect(link).toHaveAttribute('href', 'https://docs.example.com/enroll');
  expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  expect(within(card).getByText(/…$/)).toBeInTheDocument();
  // No data question: no example to keep (verify needs SQL), no save without an editor.
  expect(screen.queryByText('이 답이 맞아요 · 예시로 남기기')).not.toBeInTheDocument();
  expect(screen.queryByText('기준으로 저장')).not.toBeInTheDocument();
  // 자세히 보기: the passages in full.
  await user.click(within(card).getByRole('button', { name: '자세히 보기' }));
  const dialog = await screen.findByRole('dialog', { name: '인용한 구절 전체' });
  expect(within(dialog).getByText(/Enrollment needs an active license\./).textContent).toBe(
    'Enrollment needs an active license. '.repeat(20),
  );
});

test('the card is the basis of documents alone: none with a data question, withheld or empty', () => {
  const { rerender } = render(
    <AnswerCard question={question} agent={{ turn: turn({ question_ids: ['q-1'] }) }} />,
  );
  expect(screen.queryByText('자료 기준, 미승인')).not.toBeInTheDocument();
  rerender(
    <AnswerCard
      question={{ ...question, withheld: 'access.narrowed' }}
      agent={{ turn: turn({}) }}
    />,
  );
  expect(screen.queryByText('자료 기준, 미승인')).not.toBeInTheDocument();
  rerender(<AnswerCard question={question} agent={{ turn: turn({ document_evidence: [] }) }} />);
  expect(screen.queryByText('자료 기준, 미승인')).not.toBeInTheDocument();
});

test('an excerpt is cut at a word', () => {
  expect(excerpt('short words')).toBe('short words');
  expect(excerpt('alpha beta gamma delta', 12)).toBe('alpha beta…');
});

test('an editor may keep a document answer as an evaluation reference', () => {
  const snapshot = { project_id: 'p' } as unknown as KnowledgeSnapshot;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerCard
        question={question}
        agent={{ turn: turn({}) }}
        snapshot={snapshot}
        onVerify={() => undefined}
      />
    </QueryClientProvider>,
  );
  const card = screen.getByRole('region', { name: '자료에서 찾은 답' });
  expect(within(card).getByRole('button', { name: '기준으로 저장' })).toBeInTheDocument();
  expect(within(card).queryByText('이 답이 맞아요 · 예시로 남기기')).not.toBeInTheDocument();
});
