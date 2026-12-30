import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, test, vi } from 'vitest';
import type { Question } from '../../lib/questions';
import { ResultsExplorer, type ResultItem } from './ResultsExplorer';
import type { ResultsView } from './useThreadScreen';

const NOTE = { code: 'period.whole', params: {}, text: '전체 기간으로 계산했습니다.' };

function item(index: number, change: Partial<Question> = {}): ResultItem {
  const id = `r${index}`;
  const question = {
    id,
    conversation_id: 'c',
    project_id: 'p',
    question: `${id}번 계산에 물은 긴 질문`,
    asked_at: '2026-01-01T00:00:00Z',
    finished_at: null,
    status: 'answered',
    error: '',
    term_answer: null,
    knowledge_added: null,
    answer: {
      question: id,
      status: 'answered',
      engine: 'direct',
      spec: null,
      sql: `SELECT ${id} FROM t`,
      columns: ['지역', '건수'],
      column_types: ['varchar', 'bigint'],
      rows: [
        ['서울', `${index}1`],
        ['부산', `${index}2`],
      ],
      notes: index % 2 ? [NOTE] : [],
      message: '',
      clarification: null,
      knowledge_version: 1,
      elapsed_ms: {},
      scanned_bytes: 0,
    },
    ...change,
  } as Question;
  return { question, place: `0${index}`, title: `결과 ${index}` };
}

type Props = Partial<Parameters<typeof ResultsExplorer>[0]>;
function Desk({ items, ...more }: Props & { items: ResultItem[] }) {
  const [current, setCurrent] = useState(items[0].question.id);
  const [view, setView] = useState<ResultsView>(more.view ?? 'result');
  return (
    <QueryClientProvider client={new QueryClient()}>
      <ResultsExplorer
        settled
        opened={{ tab: 'explore', row: null, opening: 1 }}
        opener={{ current: null }}
        onClose={() => {}}
        projectId="p"
        accessEpoch={Symbol('access')}
        canEdit={false}
        onAsk={() => {}}
        onOpenKnowledge={() => {}}
        onCompare={() => {}}
        onVerify={() => {}}
        onDiscuss={() => {}}
        {...more}
        items={items}
        current={current}
        view={view}
        onShow={(id) => {
          setCurrent(id);
          setView('result');
        }}
        onShowChecks={() => setView('checks')}
      />
    </QueryClientProvider>
  );
}
const page = (id: string) => document.querySelector<HTMLElement>(`[data-result="${id}"]`);
const picker = () => screen.getByRole('group', { name: '볼 결과' });

test('one result at a time is read, the others stay as they were left', async () => {
  const user = userEvent.setup();
  render(<Desk items={[1, 2, 3].map((i) => item(i))} />);
  expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('계산 결과 3개');
  // Only what is looked at is drawn: the rest is not read in advance.
  expect(page('r1')).toBeVisible();
  expect(page('r2')).toBeNull();
  await user.click(within(page('r1')!).getByRole('button', { name: 'SQL 보기' }));
  expect(within(page('r1')!).getByRole('region', { name: 'SQL' })).toBeVisible();
  expect(screen.queryByRole('dialog')).toBeNull();

  await user.click(within(picker()).getByRole('button', { name: '02 결과 2' }));
  expect(page('r1')).not.toBeVisible();
  expect(page('r2')).toBeVisible();
  await user.selectOptions(screen.getByRole('combobox', { name: '볼 결과' }), 'r1');
  expect(page('r2')).not.toBeVisible();
  expect(within(page('r1')!).getByRole('region', { name: 'SQL' })).toBeVisible();
  expect(within(page('r1')!).getByRole('button', { name: 'SQL 보기' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
});

test('more results than fit beside each other are picked from a menu', () => {
  const { unmount } = render(<Desk items={[1, 2, 3, 4].map((i) => item(i))} />);
  expect(within(picker()).getAllByRole('button')).toHaveLength(4);
  unmount();
  render(<Desk items={[1, 2, 3, 4, 5].map((i) => item(i))} />);
  expect(screen.queryByRole('group', { name: '볼 결과' })).toBeNull();
  expect(screen.getByRole('combobox', { name: '볼 결과' })).toHaveAttribute('data-only');
  expect(screen.getAllByRole('option').map((one) => one.textContent)).toEqual(
    [1, 2, 3, 4, 5].map((i) => `0${i} · 결과 ${i}`),
  );
});

test('what is to be checked says whose it is, and leads to it', async () => {
  const user = userEvent.setup();
  render(<Desk items={[1, 2, 3].map((i) => item(i))} view="checks" />);
  const checks = screen.getByRole('region', { name: '결과별로 확인할 점' });
  expect(
    within(checks)
      .getAllByRole('heading', { level: 3 })
      .map((h) => h.textContent),
  ).toEqual(['01 결과 1', '03 결과 3']);
  expect(screen.getByRole('button', { name: '확인할 점 2' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  for (const chip of within(picker()).getAllByRole('button'))
    expect(chip).toHaveAttribute('aria-pressed', 'false');
  await user.click(within(checks).getAllByRole('button', { name: '이 결과 보기' })[1]);
  expect(page('r3')).toBeVisible();
  expect(screen.queryByRole('region', { name: '결과별로 확인할 점' })).toBeNull();
  // The way there is gone with the list: the focus is on what it led to, not on nothing.
  expect(page('r3')).toHaveFocus();
});

test('a result no longer its reader’s goes with all of it, and none is read in its place', async () => {
  const user = userEvent.setup();
  const items = [1, 2, 3].map((i) => item(i));
  const { rerender } = render(<Desk items={items} />);
  expect(document.body).toHaveTextContent('11');
  rerender(<Desk items={items.slice(1)} />);
  expect(page('r1')).toBeNull();
  expect(document.body.textContent).not.toMatch(/r1번|\b11\b/);
  expect(screen.getByRole('status')).toHaveTextContent('이 결과는 이제 볼 수 없습니다');
  expect(within(picker()).getAllByRole('button')).toHaveLength(2);
  expect(page('r2')).toBeNull();
  await user.click(within(picker()).getByRole('button', { name: '03 결과 3' }));
  expect(page('r3')).toBeVisible();
  expect(screen.queryByText(/이제 볼 수 없습니다/)).toBeNull();
});

test('it is not said how many there will be, and an answer of one result has none to pick', () => {
  const { unmount } = render(<Desk items={[item(1)]} settled={false} />);
  expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(/^계산 결과와 근거$/);
  expect(within(picker()).getAllByRole('button')).toHaveLength(1);
  unmount();
  render(<Desk items={[item(1)]} settled={false} alone />);
  expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('r1번 계산에 물은 긴 질문');
  expect(screen.queryByRole('group', { name: '볼 결과' })).toBeNull();
  expect(screen.queryByRole('combobox', { name: '볼 결과' })).toBeNull();
  expect(page('r1')).toBeVisible();
});

test('an opening on a row or a tab is that result’s own', async () => {
  const user = userEvent.setup();
  const close = vi.fn();
  render(
    <Desk
      items={[1, 2].map((i) => item(i))}
      opened={{ tab: 'explore', row: 1, opening: 4 }}
      onClose={close}
    />,
  );
  expect(within(page('r1')!).getByRole('region', { name: '선택한 결과' })).toHaveTextContent('12');
  await user.click(within(picker()).getByRole('button', { name: '02 결과 2' }));
  expect(within(page('r2')!).queryByRole('region', { name: '선택한 결과' })).toBeNull();
  await user.click(within(page('r2')!).getByRole('button', { name: '표로 보기' }));
  // Closed from wherever it is read, in one press; Escape does the same.
  await user.click(screen.getByRole('button', { name: '닫기' }));
  await user.keyboard('{Escape}');
  expect(close).toHaveBeenCalledTimes(2);
});

test('opened on a row, a result shows that and not the query read before', async () => {
  const user = userEvent.setup();
  const items = [1, 2].map((i) => item(i));
  const { rerender } = render(<Desk items={items} />);
  const query = () => within(page('r1')!).queryByRole('region', { name: 'SQL' });
  await user.click(within(page('r1')!).getByRole('button', { name: 'SQL 보기' }));
  // Opened again as it is, it stays as it was left.
  rerender(<Desk items={items} opened={{ tab: 'explore', row: null, opening: 2 }} />);
  expect(query()).toBeVisible();
  rerender(<Desk items={items} opened={{ tab: 'explore', row: 1, opening: 3 }} />);
  expect(query()).toBeNull();
  expect(within(page('r1')!).getByRole('region', { name: '선택한 결과' })).toHaveTextContent('12');
});
