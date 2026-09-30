import { render } from '@testing-library/react';
import { expect, test } from 'vitest';
import { formatSql, SqlView } from './SqlView';

test('SQL is laid out a clause to a line, its keywords marked, and left as it is when it cannot be read', async () => {
  const laid = await formatSql(
    'select count(distinct guid) as n from "dw"."sales" t where t.base_dt >= \'2026-06-01\'',
  );
  expect(laid.split('\n')[0]).toBe('SELECT');
  expect(laid).toContain('\nFROM\n');
  expect(await formatSql('not sql (((')).toBe('not sql (((');
  const { container, findByText } = render(<SqlView sql="select 1 from t" />);
  // As written until its formatter and highlighter have come, then laid out and marked.
  expect(container.textContent).toContain('select 1 from t');
  expect((await findByText('SELECT')).className).toBe('hljs-keyword');
});

test('markup written in SQL is shown as words, before and after it is marked', async () => {
  const { container, findByText } = render(<SqlView sql="select '<img src=x onerror=alert(1)>'" />);
  expect(container.querySelector('img')).toBeNull();
  await findByText('SELECT');
  expect(container.querySelector('img')).toBeNull();
  expect(container.textContent).toContain('<img src=x onerror=alert(1)>');
});
