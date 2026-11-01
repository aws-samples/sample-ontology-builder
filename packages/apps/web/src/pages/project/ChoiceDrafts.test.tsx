import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { ChoiceDrafts, createChoiceDraftStore, type DiscardedChoiceDraft } from './ChoiceDrafts';
import { ClarifyCard } from './ClarifyCard';
import { ClarificationGroup } from './ClarificationGroup';
import { clarificationOffer, emptyClarificationDraft } from './clarification-batch';
import { sending, type Question } from '../../lib/questions';

const question = (id = 'choice', conversation = 'conversation'): Question => ({
  ...sending(`Question ${id}`, conversation),
  id,
  status: 'needs_clarification',
  answer: {
    question: id,
    status: 'needs_clarification',
    spec: null,
    sql: '',
    columns: [],
    rows: [],
    notes: [],
    message: '',
    knowledge_version: 3,
    elapsed_ms: {},
    scanned_bytes: 0,
    clarification: {
      kind: 'term',
      term: 'scope',
      question: `Choose scope ${id}`,
      options: [
        { label: 'First scope', description: '', meaning: '', refers: [] },
        { label: 'Second scope', description: '', meaning: '', refers: [] },
      ],
    },
  },
});
const offer = (q = question()) => clarificationOffer(q)!;
const stored = (text: string) => ({
  ...emptyClarificationDraft(offer()),
  choice: 'text' as const,
  text,
  remember: true,
  sent: true,
});

test('store preserves raw text and explicit unset values without restoring submitted state', () => {
  const store = createChoiceDraftStore();
  store.write('project', offer(), stored('  raw\ntext \n'));
  const restored = store.read('project', offer());
  expect(restored).toMatchObject({
    choice: 'text',
    text: '  raw\ntext \n',
    remember: true,
    selected: [],
    sent: false,
  });
  restored.selected.push(9);
  expect(store.read('project', offer()).selected).toEqual([]);
  store.write('project', offer(), { ...stored(''), choice: null });
  expect(store.read('project', offer())).toMatchObject({ choice: null, text: '' });
});

test('projects, conversations, source IDs and changed offers never borrow another draft', () => {
  const store = createChoiceDraftStore();
  store.write('first-project', offer(), stored('private first draft'));
  expect(store.read('second-project', offer()).text).toBe('');
  expect(store.read('first-project', offer(question('other'))).text).toBe('');
  expect(store.read('first-project', offer(question('choice', 'other-conversation'))).text).toBe(
    '',
  );
  const changed = question();
  changed.answer = { ...changed.answer!, knowledge_version: 4 };
  expect(store.read('first-project', offer(changed)).text).toBe('');
  expect(store.prune('first-project', [changed])).toHaveLength(1);
  expect(store.read('first-project', offer()).text).toBe('');
});

test('completed and inaccessible offers are cleared, while temporarily missing sources survive', () => {
  const store = createChoiceDraftStore();
  store.write('project', offer(), stored('keep while away'));
  expect(store.prune('project', [])).toEqual([]);
  expect(store.read('project', offer()).text).toBe('keep while away');
  expect(store.prune('project', [{ ...question(), status: 'clarified' }])).toHaveLength(1);
  store.write('project', offer(), stored('remove on access change'));
  expect(store.prune('project', [{ ...question(), withheld: 'access.narrowed' }])).toHaveLength(1);
});

test('bounded retention reports evicted drafts so their preview summaries can be removed', () => {
  const store = createChoiceDraftStore();
  const discarded = Array.from({ length: 129 }, (_, index) => {
    const next = offer(question(`q${index}`));
    return store.write('project', next, {
      ...emptyClarificationDraft(next),
      text: `draft ${index}`,
    });
  }).flat();
  expect(discarded).toHaveLength(1);
  expect(discarded[0]).toMatchObject({
    projectId: 'project',
    conversationId: 'conversation',
    questionId: 'q0',
  });
  expect(store.read('project', offer(question('q0'))).text).toBe('');
  expect(store.read('project', offer(question('q128'))).text).toBe('draft 128');
  expect(store.write('project', offer(), stored('x'.repeat(1_000_001))).length).toBeGreaterThan(0);
  expect(store.read('project', offer()).text).toBe('');
});

function Single({
  show = true,
  project = 'project',
  q = question(),
  discard = vi.fn(),
}: {
  show?: boolean;
  project?: string;
  q?: Question;
  discard?: (entries: DiscardedChoiceDraft[]) => void;
}) {
  return (
    <ChoiceDrafts projectId={project} questions={[q]} onDiscard={discard}>
      {show && <ClarifyCard question={q} canReply busy={false} onReply={vi.fn()} />}
    </ChoiceDrafts>
  );
}

test('a remounted text form restores whitespace and blank text mode exactly', async () => {
  const { rerender } = render(<Single />);
  await userEvent.click(screen.getByRole('radio', { name: /직접 입력/ }));
  const text = screen.getByRole('textbox');
  await userEvent.type(text, '  raw{Shift>}{Enter}{/Shift}text  ');
  rerender(<Single show={false} />);
  rerender(<Single />);
  expect(screen.getByRole('textbox')).toHaveValue('  raw\ntext  ');
  await userEvent.clear(screen.getByRole('textbox'));
  rerender(<Single show={false} />);
  rerender(<Single />);
  expect(screen.getByRole('radio', { name: /직접 입력/ })).toHaveAttribute('aria-checked', 'true');
  expect(screen.getByRole('textbox')).toHaveValue('');
});

test('changing project resets visible form state even when source IDs happen to match', async () => {
  const { rerender } = render(<Single project="one" />);
  await userEvent.click(screen.getByRole('radio', { name: /First scope/ }));
  rerender(<Single project="two" />);
  expect(screen.getByRole('radio', { name: /First scope/ })).toHaveAttribute(
    'aria-checked',
    'false',
  );
  rerender(<Single project="one" />);
  expect(screen.getByRole('radio', { name: /First scope/ })).toHaveAttribute(
    'aria-checked',
    'true',
  );
});

test('clearing every scope item survives navigation instead of selecting all again', async () => {
  const q = question();
  q.answer = {
    ...q.answer!,
    scope_selection: {
      id: 'a'.repeat(64),
      max_selected: 2,
      parts: [
        { index: 1, question: 'First query' },
        { index: 9, question: 'Second query' },
      ],
    },
  };
  const { rerender } = render(<Single q={q} />);
  await userEvent.click(screen.getByRole('radio', { name: /제외/ }));
  await userEvent.click(screen.getByRole('tab', { name: '질문 2' }));
  await userEvent.click(screen.getByRole('radio', { name: /제외/ }));
  rerender(<Single q={q} show={false} />);
  rerender(<Single q={q} />);
  expect(screen.getByText('0 / 2개 선택')).toBeVisible();
  await userEvent.click(screen.getByRole('tab', { name: '검토' }));
  expect(screen.getByRole('button', { name: '선택한 항목 조회' })).toBeDisabled();
});

test('each grouped answer restores from its own offer after the group remounts', async () => {
  const questions = [question('first'), question('second')];
  const draw = (show: boolean) => (
    <ChoiceDrafts projectId="project" questions={questions} onDiscard={vi.fn()}>
      {show && (
        <ClarificationGroup
          questions={questions}
          canReply
          busy={false}
          onReply={vi.fn()}
          onReplyBatch={vi.fn()}
        />
      )}
    </ChoiceDrafts>
  );
  const { rerender } = render(draw(true));
  await userEvent.click(screen.getByRole('radio', { name: 'First scope' }));
  await userEvent.click(screen.getByRole('tab', { name: questions[1].question }));
  await userEvent.click(screen.getByRole('radio', { name: 'Second scope' }));
  rerender(draw(false));
  rerender(draw(true));
  expect(screen.getByRole('radio', { name: 'First scope' })).toBeChecked();
  await userEvent.click(screen.getByRole('tab', { name: questions[1].question }));
  expect(screen.getByRole('radio', { name: 'Second scope' })).toBeChecked();
});
