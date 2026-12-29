import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, expect, test } from 'vitest';
import { markdownReader, ModelMarkdown } from '../../components/ModelMarkdown';
import type { DrawnTable } from './drawn-tables';
import { DrawnTables, UnderDrawnTables } from './RepeatedTables';

// It comes on its own (ModelMarkdown): here before any test waits for what it draws.
beforeAll(async () => void (await markdownReader()));

const above: DrawnTable = {
  columns: ['매장', '주문 수', '비중'],
  rows: [
    ['강남', '1,250', '55.3%'],
    ['서초', '1,010', '44.7%'],
  ],
};
const table = (columns: string[], rows: string[][]) =>
  [columns, columns.map(() => '---'), ...rows].map((row) => `| ${row.join(' | ')} |`).join('\n');
const again = table(above.columns, above.rows);
const reply = async (text: string, drawn: DrawnTable[] = [above]) => {
  const { container } = render(
    <DrawnTables.Provider value={drawn}>
      <ModelMarkdown text={text} layout={UnderDrawnTables} />
    </DrawnTables.Provider>,
  );
  await waitFor(() => expect(container.querySelector('table')).not.toBeNull());
  return container;
};
const folded = (container: HTMLElement) =>
  container.querySelector<HTMLDetailsElement>('details.repeated-table');

test('a table that stands above word for word waits behind one line, and one press opens it where it was', async () => {
  const container = await reply(`강남이 가장 많습니다.\n\n${again}\n\n두 곳의 차이는 240건입니다.`);
  const fold = folded(container)!;
  expect(fold).not.toHaveAttribute('open');
  expect(fold.querySelector('summary')).toHaveTextContent('위 결과의 표와 같은 내용');
  // Between the words it stood between, and nothing of it is left out.
  expect(container.textContent!.replace(/\s+/g, '')).toBe(
    '강남이가장많습니다.위결과의표와같은내용매장주문수비중강남1,25055.3%서초1,01044.7%두곳의차이는240건입니다.',
  );
  await userEvent.click(fold.querySelector('summary')!);
  expect(fold).toHaveAttribute('open');
  expect(screen.getByRole('table')).toBeVisible();
});

test('the same columns in another order are the same table', async () => {
  const container = await reply(
    table(
      ['비중', '매장', '주문 수'],
      above.rows.map(([a, b, c]) => [c, a, b]),
    ),
  );
  expect(folded(container)).not.toBeNull();
});

const [first, second] = above.rows;
test.each<[string, string]>([
  ['one digit of one cell', table(above.columns, [first, ['서초', '1,011', '44.7%']])],
  ['a number written with other digits', table(above.columns, [first, ['서초', '1010', '44.7%']])],
  ['a unit in a cell', table(above.columns, [first, ['서초', '1,010건', '44.7%']])],
  ['the name of a column', table(['매장', '주문', '비중'], above.rows)],
  ['the order of its rows', table(above.columns, [second, first])],
  ['a row left out', table(above.columns, [first])],
  ['a row of its own', table(above.columns, [...above.rows, ['합계', '2,260', '100%']])],
  [
    'a column left out',
    table(
      above.columns.slice(0, 2),
      above.rows.map((row) => row.slice(0, 2)),
    ),
  ],
  [
    'a column of its own',
    table(
      [...above.columns, '순위'],
      above.rows.map((row, i) => [...row, String(i + 1)]),
    ),
  ],
  ['two columns of one name', table(['매장', '주문 수', '주문 수'], above.rows)],
])('a table that differs in %s is shown as it was written', async (_name, text) => {
  const container = await reply(text);
  expect(folded(container)).toBeNull();
  expect(screen.getByRole('table')).toBeVisible();
});

test('it says which result has it only where one alone does', async () => {
  const other = { ...above, columns: ['지점', '주문 수', '비중'] };
  const container = await reply(again, [
    { ...other, place: '01' },
    { ...above, place: '02' },
  ]);
  expect(folded(container)!.querySelector('summary')).toHaveTextContent(
    '위 결과 02의 표와 같은 내용',
  );
  const both = await reply(again, [
    { ...above, place: '01' },
    { ...above, place: '02' },
  ]);
  expect(folded(both)!.querySelector('summary')).toHaveTextContent('위 결과의 표와 같은 내용');
});

test('with nothing drawn above, a reply stands as it was written', async () => {
  expect(folded(await reply(again, []))).toBeNull();
});
