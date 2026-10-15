import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';
import { CollapsibleProgress, useProgressExpansion } from './CollapsibleProgress';

function Progress({ count, id = 'turn' }: { count: number; id?: string }) {
  const [expanded, setExpanded] = useProgressExpansion(id);
  return (
    <CollapsibleProgress
      label="Progress"
      expanded={expanded}
      onExpandedChange={setExpanded}
      items={Array.from({ length: count }, (_, i) => (
        <li key={i}>Step {i + 1}</li>
      ))}
    />
  );
}

test('automatically folds after five steps and keeps the first and latest four', () => {
  const { rerender } = render(<Progress count={5} />);
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
  rerender(<Progress count={6} />);
  expect(screen.getByText('Step 1')).toBeVisible();
  expect(screen.queryByText('Step 2')).not.toBeInTheDocument();
  expect(screen.getByText('Step 6')).toBeVisible();
  expect(screen.getByRole('button', { name: '중간 단계 1개 펼치기' })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
  rerender(<Progress count={9} />);
  expect(screen.queryByText('Step 5')).not.toBeInTheDocument();
  expect(screen.getByText('Step 6')).toBeVisible();
  expect(screen.getByText('Step 9')).toBeVisible();
});

test('an explicit expansion survives new events and resets for a different turn', async () => {
  const { rerender } = render(<Progress count={6} />);
  await userEvent.click(screen.getByRole('button'));
  rerender(<Progress count={10} />);
  expect(screen.getByText('Step 2')).toBeVisible();
  expect(screen.getByText('Step 10')).toBeVisible();
  expect(screen.getByRole('button', { name: '진행 단계 접기' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  await userEvent.click(screen.getByRole('button'));
  expect(screen.queryByText('Step 2')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button'));
  rerender(<Progress count={8} id="new-turn" />);
  expect(screen.queryByText('Step 2')).not.toBeInTheDocument();
});
