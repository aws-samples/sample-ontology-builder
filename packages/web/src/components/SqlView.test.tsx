import { render } from '@testing-library/react';
import { expect, test } from 'vitest';
import { formatSql, SqlView } from './SqlView';

test('SQL is laid out a clause to a line, its keywords marked, and left as it is when it cannot be read', () => {
  const laid = formatSql(
    'select count(distinct guid) as n from "dw"."sales" t where t.base_dt >= \'2026-06-01\'',
  );
  expect(laid.split('\n')[0]).toBe('SELECT');
  expect(laid).toContain('\nFROM\n');
  expect(formatSql('not sql (((')).toBe('not sql (((');
  const { container } = render(<SqlView sql="select 1 from t" />);
  expect(container.querySelector('.hljs-keyword')?.textContent).toBe('SELECT');
});
