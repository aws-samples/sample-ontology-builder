import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import type { ChangeSet } from '../../lib/knowledge';
import { KnowledgePanel } from './KnowledgePanel';

// The deck's decisions and what is worth a look beside them: only synthetic rows.

const set = (id: string): ChangeSet => ({
  id,
  title: id,
  // The same exclusion in both: two waiting sets that say the same thing.
  changes: [{ kind: 'exclusion.set', table: 'shop.orders', column: 'channel', value: 'test' }],
  status: 'pending',
  author: 'mina',
  created_at: '2026-10-01T00:00:00Z',
  base_version: 3,
  applied_version: null,
  decided_by: null,
});

const decisions = {
  items: [
    { id: 'change:cs1', title: 'cs1', reason: '', members: [], kind: 'pending', impact: 'unknown' },
  ],
  total: 1,
  budget_exceeded: false,
};

function panel(props: Partial<Parameters<typeof KnowledgePanel>[0]> = {}) {
  const opened = {
    passedOn: vi.fn(),
    overlaps: vi.fn(),
    pending: vi.fn(),
    proposals: vi.fn(),
  };
  render(
    <KnowledgePanel
      snapshot={undefined}
      changes={[set('cs1'), set('cs2')]}
      versions={[]}
      sources={[]}
      onOpenKnowledge={() => {}}
      onOpenSources={() => {}}
      passedOn={4}
      onOpenPassedOn={opened.passedOn}
      onOpenPending={opened.pending}
      onOpenProposals={opened.proposals}
      onOpenOverlaps={opened.overlaps}
      {...props}
    />,
  );
  return opened;
}

test('what is worth a look sits apart from the decisions, each row its own count', async () => {
  const opened = panel({ decisions });
  const top = screen.getByRole('region', { name: '우선 결정' });
  expect(within(top).getAllByRole('listitem')).toHaveLength(1);
  const others = screen.getByRole('region', { name: '그 밖에 확인할 것' });
  const rows = within(others).getAllByRole('button');
  expect(rows.map((r) => r.textContent)).toEqual([
    '겹치는 검토 대기 제안2',
    'QuerySpec이 못 한 질문4',
  ]);
  // Neither the questions passed on nor the overlaps add to the decisions' count.
  expect(screen.getByRole('button', { name: /^지식/, expanded: false })).toHaveTextContent(
    '확인할 분야 1개',
  );
  expect(screen.queryByRole('region', { name: /^확인할 것/ })).not.toBeInTheDocument();
  await userEvent.click(rows[0]);
  expect(opened.overlaps).toHaveBeenCalled();
  await userEvent.click(rows[1]);
  expect(opened.passedOn).toHaveBeenCalled();
});

test('only the rows with something to show are drawn, and none without any', () => {
  panel({ decisions: { ...decisions, items: [], total: 0 }, changes: [], passedOn: 0 });
  expect(screen.queryByRole('region', { name: '그 밖에 확인할 것' })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: '우선 결정' })).not.toBeInTheDocument();
});

test('while the decisions come their place is held, and the kinds before them are not drawn', () => {
  panel({ decisionsLoading: true });
  const held = screen.getByRole('region', { name: '우선 결정' });
  expect(held).toHaveAttribute('aria-busy', 'true');
  expect(within(held).getByRole('status')).toHaveTextContent('결정을 불러오는 중');
  expect(screen.queryByRole('button', { name: /^검토 대기 제안/ })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: /^확인할 것/ })).not.toBeInTheDocument();
  // Nothing counted on the folded line until the decisions say how many.
  expect(screen.getByRole('button', { name: /^지식/, expanded: false })).not.toHaveTextContent(
    '확인할',
  );
});

test('with nothing waiting to be decided, no card is held while the decisions come', () => {
  panel({ decisionsLoading: true, changes: [] });
  expect(screen.queryByRole('region', { name: '우선 결정' })).not.toBeInTheDocument();
});

test('when the decisions cannot be read, what waits is said by kind as before', () => {
  panel({ decisions: undefined, decisionsLoading: false });
  const check = screen.getByRole('region', { name: /확인할 것/ });
  expect(
    within(check)
      .getAllByRole('button')
      .map((b) => b.textContent),
  ).toEqual(['겹치는 검토 대기 제안2', 'QuerySpec이 못 한 질문4', '검토 대기 제안2']);
  expect(screen.queryByRole('region', { name: '그 밖에 확인할 것' })).not.toBeInTheDocument();
});
