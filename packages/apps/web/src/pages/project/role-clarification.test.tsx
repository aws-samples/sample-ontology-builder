import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QUESTION_CHARACTERS } from '../../lib/question-limit';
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

/** The offered routes and one's own words, as any ask offers; a route is never learned. */
function expectOfferedRolesAndOwnWords() {
  expect(screen.getAllByRole('radio')).toHaveLength(3);
  expect(screen.getByRole('radio', { name: /직접 입력/ })).toBeInTheDocument();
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
    expectOfferedRolesAndOwnWords();
    await userEvent.click(screen.getByRole('radio', { name: /도착 공항 기준/ }));
    expect(onReply).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: '답하기' }));
    expect(onReply).toHaveBeenCalledExactlyOnceWith({ option: 1, remember: false });
  },
);

test('Enter submits the focused relationship, not the previously selected one', async () => {
  const onReply = vi.fn();
  render(<ClarifyCard question={roleQuestion('q1')} canReply busy={false} onReply={onReply} />);
  expectOfferedRolesAndOwnWords();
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
  expectOfferedRolesAndOwnWords();
  await userEvent.click(screen.getByRole('radio', { name: '출발 공항 기준' }));
  await userEvent.click(screen.getByRole('tab', { name: questions[1].question }));
  expectOfferedRolesAndOwnWords();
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

test.each(['choice', 'term'] as const)(
  'a relationship answered in words sends the words, never learned, when kind is %s',
  async (kind) => {
    const onReply = vi.fn();
    render(
      <ClarifyCard question={roleQuestion('q1', kind)} canReply busy={false} onReply={onReply} />,
    );
    await userEvent.click(screen.getByRole('radio', { name: /직접 입력/ }));
    const submit = screen.getByRole('button', { name: '답하기' });
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByRole('textbox'), '  둘 다 아니고 경유 공항 기준  ');
    expect(screen.queryByRole('checkbox')).toBeNull();
    await userEvent.click(submit);
    expect(onReply).toHaveBeenCalledExactlyOnceWith({
      text: '둘 다 아니고 경유 공항 기준',
      remember: false,
    });
  },
);

test('grouped relationship choices take one answered in words beside a pick', async () => {
  const questions = [roleQuestion('q1'), roleQuestion('q2', 'term')];
  const onReplyBatch = vi.fn();
  render(
    <ClarificationGroup
      questions={questions}
      canReply
      busy={false}
      onReply={vi.fn()}
      onReplyBatch={onReplyBatch}
    />,
  );
  await userEvent.click(screen.getByRole('radio', { name: /직접 입력/ }));
  await userEvent.type(screen.getByRole('textbox'), '둘 다 아니고 경유 공항 기준');
  expect(screen.queryByRole('checkbox')).toBeNull();
  await userEvent.click(screen.getByRole('tab', { name: questions[1].question }));
  await userEvent.click(screen.getByRole('radio', { name: '도착 공항 기준' }));
  await userEvent.click(screen.getByRole('tab', { name: '검토' }));
  expect(screen.getByText('둘 다 아니고 경유 공항 기준')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '답변 제출하고 계속' }));
  expect(onReplyBatch).toHaveBeenCalledExactlyOnceWith([
    expect.objectContaining({
      question_id: 'q1',
      reply: { text: '둘 다 아니고 경유 공항 기준', remember: false },
    }),
    expect.objectContaining({ question_id: 'q2', reply: { option: 1, remember: false } }),
  ]);
});

test('a retained own-words draft for a relationship is sent as words, never remembered', () => {
  const offer = clarificationOffer(roleQuestion('q1', 'term'))!;
  const retained = {
    ...emptyClarificationDraft(offer),
    choice: 'text' as const,
    text: ' 경유 공항 기준 ',
    remember: true,
  };
  expect(clarificationReply(offer, retained)).toEqual({ text: '경유 공항 기준', remember: false });
  expect(clarificationReply(offer, { ...retained, text: '   ' })).toBeUndefined();
  expect(clarificationReply(offer, { ...retained, choice: 0 })).toEqual({
    option: 0,
    remember: false,
  });
});

test('grouped own words past the limit are kept, said too long, and hold the submission', async () => {
  const questions = [roleQuestion('q1'), roleQuestion('q2', 'term')];
  const onReplyBatch = vi.fn();
  render(
    <ClarificationGroup
      questions={questions}
      canReply
      busy={false}
      onReply={vi.fn()}
      onReplyBatch={onReplyBatch}
    />,
  );
  await userEvent.click(screen.getByRole('radio', { name: /직접 입력/ }));
  const long = '경'.repeat(QUESTION_CHARACTERS + 1);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: long } });
  expect(screen.getByRole('textbox')).toHaveValue(long);
  expect(screen.getByRole('alert')).toHaveTextContent('10,001자입니다.');
  const offer = clarificationOffer(questions[0])!;
  const draft = { ...emptyClarificationDraft(offer), choice: 'text' as const, text: long };
  expect(clarificationReply(offer, draft)).toBeUndefined();
  await userEvent.click(screen.getByRole('tab', { name: questions[1].question }));
  await userEvent.click(screen.getByRole('radio', { name: '도착 공항 기준' }));
  await userEvent.click(screen.getByRole('tab', { name: '검토' }));
  expect(screen.getByRole('button', { name: '답변 제출하고 계속' })).toBeDisabled();
  expect(onReplyBatch).not.toHaveBeenCalled();
});
