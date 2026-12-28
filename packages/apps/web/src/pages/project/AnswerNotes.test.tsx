import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test } from 'vitest';
import i18n from '../../i18n';
import type { Note } from '../../lib/notes';
import { AnswerNotes } from './AnswerNotes';

const note = (code: string, text: string, params: Note['params'] = {}): Note => ({
  code,
  text,
  params,
});
// Words with no code of their own come as `text`.
const words = (text: string) => note('text', text, { text });
const READING = words('결제일을 기준으로 8월을 계산했습니다.');
const JOIN = note('join.selected', '매장: 주문 → 매장 관계로 계산했습니다.', {
  reference: '매장',
  relationship: '주문 → 매장',
});
const RANGE = note('period.range', '2026-08-01~2026-08-31 기준입니다.', {
  start: '2026-08-01',
  end: '2026-08-31',
});
const UNTIL = note('period.covered_until', '데이터가 2026-08-20까지만 있습니다.', {
  start: '2026-08-01',
  newest: '2026-08-20',
});
const DEFINED = note('word.read_as', "'단골'은(는) 이렇게 읽었습니다", {
  word: '단골',
  meaning: '한 달에 두 번 이상 산 고객',
});
// As the server sends it where it only has words.
const LINKED = note('text', '질문과 관련된 테이블만 골라 자세히 보냈습니다(다른 테이블은 이름만).');

afterEach(() => act(() => i18n.changeLanguage('ko')));

test('the button counts what to check, and its window says that before how it was counted', async () => {
  render(<AnswerNotes compact notes={[READING, JOIN, RANGE, DEFINED, UNTIL, LINKED]} />);
  const button = screen.getByRole('button', { name: '해석 노트 6, 확인할 점 2' });
  expect(button).toHaveTextContent(/^2$/);
  await userEvent.click(button);
  const window = screen.getByRole('dialog', { name: '이 답을 어떻게 읽고 셌는지' });
  // How it was read leads, as words of its own rather than one more item.
  expect(within(window).getByText(READING.text).tagName).toBe('P');
  const said = (name: string) =>
    within(within(window).getByRole('region', { name }))
      .getAllByRole('listitem')
      .map((item) => item.textContent);
  // When comes first in each.
  expect(said('확인할 점')).toEqual([
    expect.stringContaining('2026-08-20까지만'),
    expect.stringContaining("'단골'"),
  ]);
  expect(said('계산한 방법')).toEqual([
    '2026-08-01~2026-08-31 기준입니다.',
    '매장: 주문 → 매장 관계로 계산했습니다.',
  ]);
  const regions = within(window)
    .getAllByRole('heading', { level: 3 })
    .map((heading) => heading.textContent);
  expect(regions).toEqual(['확인할 점', '계산한 방법']);
});

test('what was done on the way is folded, and said in the reader language even when sent as text', async () => {
  await act(() => i18n.changeLanguage('en'));
  render(<AnswerNotes compact notes={[READING, RANGE, LINKED]} />);
  // Nothing to check: no number beside the button.
  const button = screen.getByRole('button', { name: '3 notes on how it was read' });
  expect(button).toHaveTextContent(/^$/);
  await userEvent.click(button);
  const linked = screen.getByText(/^Only the tables/);
  expect(linked).not.toBeVisible();
  await userEvent.click(screen.getByText('Processing notes 1'));
  expect(linked).toBeVisible();
  expect(screen.queryByText(LINKED.text)).toBeNull();
});

test('with nothing else to say, what was done on the way is open', async () => {
  render(<AnswerNotes notes={[LINKED]} />);
  await userEvent.click(screen.getByRole('button', { name: '해석 노트 1' }));
  expect(screen.getByText(LINKED.text)).toBeVisible();
});
