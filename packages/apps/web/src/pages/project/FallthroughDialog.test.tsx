import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { PassedOnReport } from '../../lib/fallthroughs';
import { FallthroughDialog, pathsTaken } from './FallthroughDialog';

afterEach(() => vi.unstubAllGlobals());

const example = (id: string, question: string, engine: string) => ({
  question_id: id,
  question,
  asked_at: '',
  engine,
  reason: '',
});

const report: PassedOnReport = {
  asked: 20,
  passed_on: 7,
  groups: [
    {
      name: '',
      kind: 'empty',
      count: 2,
      answered_by: { '': 2 },
      examples: [example('q3', 'kiosk visitors', '')],
    },
    {
      name: 'share within each group',
      kind: 'shape',
      count: 5,
      answered_by: { ontop: 3, direct: 1, '': 1 },
      examples: [
        example('q1', 'VIP share of each channel', 'ontop'),
        example('q2', 'returns share', 'direct'),
      ],
    },
  ],
};

test('every question asked is counted once by the path that answered it', () => {
  expect(pathsTaken(report)).toEqual({ queryspec: 13, ontop: 3, direct: 1, none: 3 });
});

test('what the QuerySpec could not say comes most met first, the first opened as what to learn next', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json(report)),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <FallthroughDialog projectId="p1" open onClose={() => {}} />
    </QueryClientProvider>,
  );
  const dialog = await screen.findByRole('dialog', { name: 'QuerySpec이 못 한 질문' });
  expect(await within(dialog).findByText('35%')).toBeInTheDocument();
  // Each path is named with its count, not told by its colour alone.
  expect(within(dialog).getByText('못 답함').parentElement).toHaveTextContent('못 답함3');
  const [first, second] = within(dialog)
    .getAllByRole('button', { expanded: undefined })
    .filter((b) => b.hasAttribute('aria-expanded'));
  expect(first).toHaveTextContent('share within each group');
  expect(first).toHaveTextContent('다음에 배울 것');
  // What answered them is said in words to a screen reader.
  expect(first).toHaveTextContent('Ontop이 답함 3, 직접 쓴 SQL이 답함 1, 못 답함 1');
  expect(first).toHaveAttribute('aria-expanded', 'true');
  expect(within(dialog).getByText('VIP share of each channel')).toBeVisible();
  expect(second).toHaveAttribute('aria-expanded', 'false');
  expect(within(dialog).getByText('kiosk visitors')).not.toBeVisible();
  await userEvent.click(second);
  expect(second).toHaveAttribute('aria-expanded', 'true');
  expect(within(dialog).getByText('kiosk visitors')).toBeVisible();
});
