import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test } from 'vitest';
import { useDraft } from './draft';
import { QUESTION_CHARACTERS } from './question-limit';

afterEach(() => sessionStorage.clear());

function Box({ at }: { at: string }) {
  const [text, setText] = useDraft(at);
  return (
    <>
      <textarea aria-label="question" value={text} onChange={(e) => setText(e.target.value)} />
      <button type="button" onClick={() => setText('')}>
        send
      </button>
    </>
  );
}

test('what is written comes back after the page is left and opened again, in this tab only', async () => {
  const { unmount } = render(<Box at="draft:p1:new" />);
  await userEvent.type(screen.getByLabelText('question'), 'revenue by month');
  unmount();
  render(<Box at="draft:p1:new" />);
  expect(screen.getByLabelText('question')).toHaveValue('revenue by month');
  expect(Object.keys(localStorage).filter((k) => k.startsWith('draft'))).toEqual([]);
});

test('each conversation has its own draft, and sending clears it', async () => {
  const { rerender } = render(<Box at="draft:p1:c1" />);
  await userEvent.type(screen.getByLabelText('question'), 'first');
  rerender(<Box at="draft:p1:c2" />);
  expect(screen.getByLabelText('question')).toHaveValue('');
  rerender(<Box at="draft:p1:c1" />);
  expect(screen.getByLabelText('question')).toHaveValue('first');
  await userEvent.click(screen.getByRole('button', { name: 'send' }));
  expect(sessionStorage.getItem('draft:p1:c1')).toBeNull();
});

test('a draft past the question limit comes back whole, and storage refusing it costs nothing else', () => {
  sessionStorage.setItem('draft:p1:new', 'x'.repeat(QUESTION_CHARACTERS + 50));
  render(<Box at="draft:p1:new" />);
  expect((screen.getByLabelText('question') as HTMLTextAreaElement).value).toHaveLength(
    QUESTION_CHARACTERS + 50,
  );
  const setItem = Storage.prototype.setItem;
  Storage.prototype.setItem = () => {
    throw new Error('QuotaExceededError');
  };
  act(() => screen.getByRole('button', { name: 'send' }).click());
  expect(() => render(<Box at="draft:p1:other" />)).not.toThrow();
  Storage.prototype.setItem = setItem;
});
