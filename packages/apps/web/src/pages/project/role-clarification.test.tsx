import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { sending, type Clarification, type Question } from '../../lib/questions';
import { ClarifyCard } from './ClarifyCard';
import { ClarificationGroup } from './ClarificationGroup';
import {
  clarificationOffer,
  clarificationReply,
  emptyClarificationDraft,
} from './clarification-batch';

function roleQuestion(id: string, kind: Clarification['kind'] = 'choice'): Question {
  return {
    ...sending(`${id} 항공편을 주별로 집계해 주세요.`, 'c'),
    id,
    status: 'needs_clarification',
    answer: {
      question: '',
      status: 'needs_clarification',
      spec: null,
      sql: '',
      columns: [],
      rows: [],
      notes: [],
      message: '',
      knowledge_version: 12,
      elapsed_ms: {},
      scanned_bytes: 0,
      clarification: {
        kind,
        term: '공항',
        question: '출발 공항과 도착 공항 중 어느 곳을 기준으로 집계할까요?',
        options: [
          ['출발 공항 기준', 'origin_id'],
          ['도착 공항 기준', 'destination_id'],
        ].map(([label, column]) => ({
          label,
          description: '',
          meaning: '',
          refers: [],
          join_path: {
            start: 'db.flights',
            table: 'db.airports',
            field: 'dimensions.0',
            via: [`db.flights.${column} -> db.airports.id`],
            signature: `${id}-offered-paths`,
          },
        })),
      },
    },
  };
}

function expectOnlyOfferedRoles() {
  expect(screen.getAllByRole('radio')).toHaveLength(2);
  expect(screen.queryByRole('radio', { name: /직접 입력/ })).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(screen.queryByText(/지식에 기억하기/)).toBeNull();
}

test.each(['choice', 'term'] as const)(
  'relationship choices send the clicked option without learning even when kind is %s',
  async (kind) => {
    const onReply = vi.fn();
    render(
      <ClarifyCard question={roleQuestion('q1', kind)} canReply busy={false} onReply={onReply} />,
    );
    expectOnlyOfferedRoles();
    await userEvent.click(screen.getByRole('radio', { name: /도착 공항 기준/ }));
    expect(onReply).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: '답하기' }));
    expect(onReply).toHaveBeenCalledExactlyOnceWith({ option: 1, remember: false });
  },
);

test('Enter submits the focused relationship, not the previously selected one', async () => {
  const onReply = vi.fn();
  render(<ClarifyCard question={roleQuestion('q1')} canReply busy={false} onReply={onReply} />);
  expectOnlyOfferedRoles();
  await userEvent.click(screen.getByRole('radio', { name: /출발 공항 기준/ }));
  screen.getByRole('radio', { name: /도착 공항 기준/ }).focus();
  await userEvent.keyboard('{Enter}');
  expect(onReply).toHaveBeenCalledExactlyOnceWith({ option: 1, remember: false });
});

test('grouped relationship choices preserve both offers and submit their indexes after review', async () => {
  const questions = [roleQuestion('q1'), roleQuestion('q2', 'term')];
  const onReply = vi.fn();
  const onReplyBatch = vi.fn();
  render(
    <ClarificationGroup
      questions={questions}
      canReply
      busy={false}
      onReply={onReply}
      onReplyBatch={onReplyBatch}
    />,
  );
  expectOnlyOfferedRoles();
  await userEvent.click(screen.getByRole('radio', { name: '출발 공항 기준' }));
  await userEvent.click(screen.getByRole('tab', { name: questions[1].question }));
  expectOnlyOfferedRoles();
  await userEvent.click(screen.getByRole('radio', { name: '도착 공항 기준' }));
  await userEvent.click(screen.getByRole('tab', { name: '검토' }));
  expect(screen.getByText('출발 공항 기준')).toBeVisible();
  expect(screen.getByText('도착 공항 기준')).toBeVisible();
  const submit = screen.getByRole('button', { name: '답변 제출하고 계속' });
  expect(submit).toBeEnabled();
  submit.focus();
  await userEvent.keyboard('{Enter}');
  expect(onReply).not.toHaveBeenCalled();
  expect(onReplyBatch).toHaveBeenCalledExactlyOnceWith(
    questions.map((question, index) => ({
      question_id: question.id,
      knowledge_version: 12,
      clarification: question.answer!.clarification,
      scope_selection: null,
      reply: { option: index, remember: false },
    })),
  );
});

test('a retained free-text draft cannot become a relationship reply or remembered term', () => {
  const offer = clarificationOffer(roleQuestion('q1', 'term'))!;
  const stale = {
    ...emptyClarificationDraft(offer),
    choice: 'text' as const,
    text: '출발 공항',
    remember: true,
  };
  expect(clarificationReply(offer, stale)).toBeUndefined();
  expect(clarificationReply(offer, { ...stale, choice: 0 })).toEqual({
    option: 0,
    remember: false,
  });
});
