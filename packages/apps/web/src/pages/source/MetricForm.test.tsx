import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import type { TableKnowledge } from '../../lib/knowledge';
import { MetricForm } from './MetricForm';
import type { MetricDraft } from './knowledge-edits';

const table = {
  id: 't1',
  name: 'sales',
  columns: [{ name: 'region' }, { name: 'amount' }],
} as unknown as TableKnowledge;

test('an in condition is typed as text, commas and spaces kept, and saved as its list', async () => {
  const saved: MetricDraft[] = [];
  render(
    <MetricForm
      table={table}
      title="지표"
      open
      onClose={() => {}}
      onSave={(metric) => saved.push(metric)}
      initial={{
        label: '매출',
        description: '',
        synonyms: [],
        aggregation: 'sum',
        target_column: 'amount',
        time_column: null,
        filters: [{ column: 'region', op: 'in', value: [] }],
      }}
    />,
  );
  const value = screen.getByRole('textbox', { name: '값' });
  await userEvent.type(value, 'New York, Seoul');
  // As typed: the comma and the space were not eaten on the way.
  expect(value).toHaveValue('New York, Seoul');
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));
  expect(saved[0].filters).toEqual([{ column: 'region', op: 'in', value: ['New York', 'Seoul'] }]);
});
