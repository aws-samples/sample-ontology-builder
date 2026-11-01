import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { sending, type Question } from '../../lib/questions';
import { EmptyResults } from './EmptyResults';
import type { EmptyResultItem } from './result-summary';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: { count?: number }) =>
      ({
        'emptyResults.title': '조회 결과',
        'emptyResults.count': `${values?.count}개`,
        'emptyResults.scope': '선택한 조건 안에서 조회한 결과입니다.',
        'emptyResults.subject': '조회 대상',
        'emptyResults.result': '결과',
        'emptyResults.status': '조건에 맞는 기록 없음',
        'emptyResults.details': '상세 보기',
        'emptyResults.hideDetails': '상세 닫기',
      })[key] ?? key,
  }),
}));

const items: EmptyResultItem[] = [
  { id: 'result:one', title: '서비스 A · 한국' },
  { id: 'result-two', title: '서비스 B · 일본' },
].map(({ id, title }) => ({
  title,
  question: { ...sending(`Original question ${id}`, 'conversation'), id, status: 'answered' },
}));

const row = (id: string) =>
  document.querySelector<HTMLTableRowElement>(`.empty-results-row[data-question-id="${id}"]`)!;

function detail(question: Question) {
  return (
    <article data-question-id={question.id} data-testid={`detail-${question.id}`}>
      {question.question}
    </article>
  );
}

test('the compact table preserves saved question identities and full titles without loading details', () => {
  const details = vi.fn(detail);
  render(<EmptyResults items={items} renderDetails={details} />);
  const table = screen.getByRole('table', { name: '조회 결과 2개' });
  expect(within(table).getAllByRole('columnheader')).toHaveLength(3);
  expect(within(table).getAllByRole('rowheader')).toHaveLength(2);
  expect(screen.getAllByText('조건에 맞는 기록 없음')).toHaveLength(2);
  expect(screen.getByText('선택한 조건 안에서 조회한 결과입니다.')).toBeVisible();
  for (const item of items) {
    expect(row(item.question.id)).toBeVisible();
    expect(within(row(item.question.id)).getByText(item.title)).toHaveAttribute(
      'title',
      item.title,
    );
    const button = within(row(item.question.id)).getByRole('button');
    expect(button).toHaveAccessibleName(`상세 보기 ${item.title}`);
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(document.getElementById(button.getAttribute('aria-controls')!)).not.toBeVisible();
  }
  expect(details).not.toHaveBeenCalled();
});

test('only one original detail card renders and navigation finds its visible row first', async () => {
  const details = vi.fn(detail);
  render(<EmptyResults items={items} renderDetails={details} />);
  await userEvent.click(within(row(items[0].question.id)).getByRole('button'));
  expect(details).toHaveBeenCalledExactlyOnceWith(items[0].question);
  expect(screen.getByTestId(`detail-${items[0].question.id}`)).toBeVisible();
  expect(document.querySelector(`[data-question-id="${items[0].question.id}"]`)).toBe(
    row(items[0].question.id),
  );
  await userEvent.click(within(row(items[1].question.id)).getByRole('button'));
  expect(details).toHaveBeenLastCalledWith(items[1].question);
  expect(screen.queryByTestId(`detail-${items[0].question.id}`)).toBeNull();
  expect(screen.getByTestId(`detail-${items[1].question.id}`)).toBeVisible();
  await userEvent.click(within(row(items[1].question.id)).getByRole('button'));
  expect(screen.queryByTestId(`detail-${items[1].question.id}`)).toBeNull();
  expect(details).toHaveBeenCalledTimes(2);
});

test('reordering preserves the open question and its detail DOM by saved ID', async () => {
  const { rerender } = render(<EmptyResults items={items} renderDetails={detail} />);
  await userEvent.click(within(row(items[0].question.id)).getByRole('button'));
  const original = screen.getByTestId(`detail-${items[0].question.id}`);
  rerender(<EmptyResults items={[items[1], items[0]]} renderDetails={detail} />);
  expect(screen.getByTestId(`detail-${items[0].question.id}`)).toBe(original);
  expect(within(row(items[0].question.id)).getByRole('button')).toHaveAttribute(
    'aria-expanded',
    'true',
  );
});

test('removing the open result closes its details without restoring stale content on reappearance', async () => {
  const details = vi.fn(detail);
  const { rerender } = render(<EmptyResults items={items} renderDetails={details} />);
  await userEvent.click(within(row(items[0].question.id)).getByRole('button'));
  rerender(<EmptyResults items={[items[1]]} renderDetails={details} />);
  expect(screen.queryByTestId(`detail-${items[0].question.id}`)).toBeNull();
  expect(details).toHaveBeenCalledTimes(1);
  rerender(<EmptyResults items={items} renderDetails={details} />);
  expect(screen.queryByTestId(`detail-${items[0].question.id}`)).toBeNull();
  expect(within(row(items[0].question.id)).getByRole('button')).toHaveAttribute(
    'aria-expanded',
    'false',
  );
  expect(details).toHaveBeenCalledTimes(1);
});

test('opening details never submits a form and retains the original card actions', async () => {
  const submit = vi.fn((event) => event.preventDefault());
  const inspect = vi.fn();
  render(
    <form onSubmit={submit}>
      <EmptyResults
        items={items}
        renderDetails={() => (
          <button type="button" onClick={inspect}>
            Original action
          </button>
        )}
      />
    </form>,
  );
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.queryByRole('radio')).toBeNull();
  await userEvent.click(within(row(items[0].question.id)).getByRole('button'));
  await userEvent.click(screen.getByRole('button', { name: 'Original action' }));
  expect(inspect).toHaveBeenCalledOnce();
  await userEvent.click(within(row(items[0].question.id)).getByRole('button'));
  expect(submit).not.toHaveBeenCalled();
});

test('no summary or detail rendering remains when there are no items', () => {
  const details = vi.fn(detail);
  const { container } = render(<EmptyResults items={[]} renderDetails={details} />);
  expect(container).toBeEmptyDOMElement();
  expect(details).not.toHaveBeenCalled();
});
