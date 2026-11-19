import { render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { AgentTurn, DocumentPassage } from '../../lib/agentChat';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { AnswerCard } from './AnswerCard';
import { DocumentAnswerCard } from './DocumentAnswerCard';
import { documentsApi } from '../../lib/documents';

afterEach(() => vi.restoreAllMocks());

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

test('document references stay compact and open only the selected document excerpts', async () => {
  const user = userEvent.setup();
  render(<AnswerCard question={question} agent={{ turn: turn({}) }} markdown />);
  const card = screen.getByRole('region', { name: '자료에서 찾은 답' });
  expect(within(card).getByText('자료 기준, 미승인')).toBeInTheDocument();
  expect(within(card).getByText('자료 2건에서 찾은 내용')).toBeInTheDocument();
  expect(within(card).getByText('[1]')).toBeInTheDocument();
  expect(within(card).getByText('[2]')).toBeInTheDocument();
  expect(within(card).queryByText(passage({}).text)).not.toBeInTheDocument();
  expect(within(card).queryByRole('link')).not.toBeInTheDocument();
  expect(screen.queryByText('이 답이 맞아요 · 확인한 답으로 남기기')).not.toBeInTheDocument();
  expect(screen.queryByText('기준으로 저장')).not.toBeInTheDocument();
  await user.click(
    within(card).getByRole('button', { name: '[2] Enrollment page 인용한 구절 보기' }),
  );
  const dialog = await screen.findByRole('dialog', { name: '인용한 구절' });
  expect(
    within(dialog)
      .getByText(/Enrollment needs an active license\./)
      .textContent?.trimEnd(),
  ).toBe('Enrollment needs an active license. '.repeat(20).trimEnd());
  expect(within(dialog).queryByText(passage({}).text)).not.toBeInTheDocument();
  const link = within(dialog).getByRole('link', { name: '원본 페이지 열기' });
  expect(link).toHaveAttribute('href', 'https://docs.example.com/enroll');
  expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  expect(within(dialog).getByText(/전체 내용은 원문/)).toBeInTheDocument();
  await user.click(within(dialog).getByRole('button', { name: '닫기' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('one reference groups passages by document ID and keeps equally named documents separate', async () => {
  const user = userEvent.setup();
  const passages = [
    passage({ page: 3 }),
    passage({ segment: 5, section: 'Networks', text: 'Wi-Fi is allowed.' }),
    passage({ document_id: 'other-guide', text: 'This is a separate document.' }),
  ];
  render(<DocumentAnswerCard question={question} passages={passages} />);
  const first = screen.getByRole('button', { name: '[1] Setup guide.pdf 인용한 구절 보기' });
  expect(
    screen.getByRole('button', { name: '[2] Setup guide.pdf 인용한 구절 보기' }),
  ).toBeInTheDocument();
  first.focus();
  await user.keyboard('{Enter}');
  const dialog = await screen.findByRole('dialog', { name: '인용한 구절' });
  expect(within(dialog).getByText('인용 2곳')).toBeInTheDocument();
  expect(within(dialog).getByText(passage({}).text)).toBeInTheDocument();
  expect(within(dialog).getByText('Wi-Fi is allowed.')).toBeInTheDocument();
  expect(within(dialog).getByText('3쪽')).toBeInTheDocument();
  expect(within(dialog).getByText(/수정/)).toBeInTheDocument();
  expect(within(dialog).queryByText('This is a separate document.')).not.toBeInTheDocument();
});

test('the card remains documents-only and absent for withheld or empty answers', () => {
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

test.each([
  { withheld: 'source.access' },
  { cancel_requested: true },
  { status: 'cancelled' as const },
  { status: 'failed' as const },
])('an open excerpt disappears when the answer becomes unavailable: %j', async (change) => {
  const user = userEvent.setup();
  const { rerender } = render(<DocumentAnswerCard question={question} passages={[passage({})]} />);
  await user.click(screen.getByRole('button', { name: '[1] Setup guide.pdf 인용한 구절 보기' }));
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  rerender(<DocumentAnswerCard question={{ ...question, ...change }} passages={[passage({})]} />);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.queryByText(passage({}).text)).not.toBeInTheDocument();
  rerender(<DocumentAnswerCard question={question} passages={[passage({})]} />);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('a removed selected document never leaves its excerpts open', async () => {
  const user = userEvent.setup();
  const { rerender } = render(<DocumentAnswerCard question={question} passages={[passage({})]} />);
  await user.click(screen.getByRole('button', { name: '[1] Setup guide.pdf 인용한 구절 보기' }));
  rerender(
    <DocumentAnswerCard
      question={question}
      passages={[passage({ document_id: 'other', text: 'Other source.' })]}
    />,
  );
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.queryByText(passage({}).text)).not.toBeInTheDocument();
  rerender(<DocumentAnswerCard question={question} passages={[passage({})]} />);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('opening the original uses the authorized endpoint and reports errors without unsafe links', async () => {
  const user = userEvent.setup();
  const file = vi.spyOn(documentsApi, 'file').mockRejectedValueOnce(new Error('unavailable'));
  const open = vi.spyOn(window, 'open').mockReturnValue(null);
  render(
    <DocumentAnswerCard
      question={question}
      passages={[passage({ source_url: 'javascript:alert(1)' })]}
      projectId="p"
    />,
  );
  await user.click(screen.getByRole('button', { name: '[1] Setup guide.pdf 인용한 구절 보기' }));
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).queryByRole('link')).not.toBeInTheDocument();
  await user.click(within(dialog).getByRole('button', { name: '원문 열기' }));
  expect(file).toHaveBeenCalledWith('p', 'guide');
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('원문을 열지 못했습니다');
  expect(open).not.toHaveBeenCalled();
  file.mockResolvedValueOnce({
    url: 'https://files.example.com/guide.pdf',
    media_type: 'application/pdf',
  });
  await user.click(within(dialog).getByRole('button', { name: '원문 열기' }));
  expect(open).toHaveBeenCalledWith(
    'https://files.example.com/guide.pdf',
    '_blank',
    'noopener,noreferrer',
  );
});

test('an editor may still keep the document answer as an evaluation reference', () => {
  const snapshot = { project_id: 'p', tables: [], metrics: [] } as unknown as KnowledgeSnapshot;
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
  expect(within(card).queryByText('이 답이 맞아요 · 확인한 답으로 남기기')).not.toBeInTheDocument();
});

test('body and footer use the same document numbers and open the same selected source popup', async () => {
  const user = userEvent.setup();
  const published = [
    {
      id: 'saved-section-1',
      index: 0,
      text: 'This paragraph cites the second document.',
      kinds: ['source' as const],
      references: [{ id: 'site', kind: 'source' as const }],
    },
    {
      id: 'saved-section-2',
      index: 1,
      text: 'This paragraph cites both documents.',
      kinds: ['source' as const],
      references: [
        { id: 'graph-guide', kind: 'source' as const, document_id: 'guide' },
        { id: 'site', kind: 'source' as const },
      ],
    },
  ];
  const { container } = render(
    <AnswerCard question={question} agent={{ turn: turn({ published_sections: published }) }} />,
  );
  await waitFor(() =>
    expect(container.querySelectorAll('[data-answer-section] p')).toHaveLength(2),
  );
  const firstSection = container.querySelector(
    '[data-answer-section="saved-section-1"]',
  ) as HTMLElement;
  const paragraph = firstSection.querySelector('p');
  const bodyButton = within(firstSection).getByRole('button', {
    name: '[2] Enrollment page 인용한 구절 보기',
  });
  expect(within(firstSection).queryByRole('button', { name: /^\[1\]/ })).not.toBeInTheDocument();
  const footer = screen.getByRole('region', { name: '자료에서 찾은 답' });
  const footerButton = within(footer).getByRole('button', {
    name: '[2] Enrollment page 인용한 구절 보기',
  });
  expect(bodyButton).toHaveAttribute('aria-controls', footerButton.getAttribute('aria-controls'));
  await user.click(bodyButton);
  const popup = screen.getByRole('dialog', { name: '인용한 구절' });
  expect(within(popup).getByRole('heading', { name: 'Enrollment page' })).toBeInTheDocument();
  expect(within(popup).queryByText(passage({}).text)).not.toBeInTheDocument();
  expect(firstSection.querySelector('p')).toBe(paragraph);
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
  await user.click(within(popup).getByRole('button', { name: '닫기' }));
  await user.click(
    within(footer).getByRole('button', { name: '[1] Setup guide.pdf 인용한 구절 보기' }),
  );
  expect(within(screen.getByRole('dialog')).getByText(passage({}).text)).toBeInTheDocument();
});

test('legacy prose keeps footer references without guessing body citations', async () => {
  const { container } = render(<AnswerCard question={question} agent={{ turn: turn({}) }} />);
  expect(container.querySelectorAll('.agent-document-citation')).toHaveLength(0);
  expect(
    screen.getByRole('button', { name: '[1] Setup guide.pdf 인용한 구절 보기' }),
  ).toBeInTheDocument();
});

test('body citations disappear with their readable passages and close an open popup', async () => {
  const user = userEvent.setup();
  const saved = {
    id: 'saved-section',
    index: 0,
    text: 'This paragraph cites the document.',
    kinds: ['source' as const],
    references: [{ id: 'guide', kind: 'source' as const }],
  };
  const { container, rerender } = render(
    <AnswerCard question={question} agent={{ turn: turn({ published_sections: [saved] }) }} />,
  );
  const section = container.querySelector('[data-answer-section]') as HTMLElement;
  await user.click(
    within(section).getByRole('button', { name: '[1] Setup guide.pdf 인용한 구절 보기' }),
  );
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  rerender(
    <AnswerCard
      question={question}
      agent={{ turn: turn({ published_sections: [saved], document_evidence: [] }) }}
    />,
  );
  expect(container.querySelector('.agent-document-citation')).toBeNull();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.queryByText(passage({}).text)).not.toBeInTheDocument();
  rerender(
    <AnswerCard question={question} agent={{ turn: turn({ published_sections: [saved] }) }} />,
  );
  expect(container.querySelector('.agent-document-citation')).not.toBeNull();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

test('a calculation-bearing turn never gets document-only inline citations', () => {
  const saved = {
    id: 'saved-section',
    index: 0,
    text: 'The existing calculated result.',
    kinds: ['source' as const],
    references: [{ id: 'guide', kind: 'source' as const }],
  };
  const { container } = render(
    <AnswerCard
      question={question}
      agent={{ turn: turn({ question_ids: ['data-question'], published_sections: [saved] }) }}
    />,
  );
  expect(container.querySelector('.agent-document-citation')).toBeNull();
  expect(screen.queryByRole('region', { name: '자료에서 찾은 답' })).not.toBeInTheDocument();
});
