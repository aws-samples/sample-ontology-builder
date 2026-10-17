import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, test } from 'vitest';
import { proposalsOf, type KnowledgeSnapshot, type TableKnowledge } from '../../lib/knowledge';
import { decisionsOf } from '../../lib/review-decisions';
import { DraftProvider, useDraft } from './DraftContext';
import { NoValueBatchReview } from './NoValueBatchReview';

beforeEach(() => localStorage.clear());

function table(id: string, source_description = 'Missing: _'): TableKnowledge {
  return {
    id,
    label: id,
    name: id,
    database: 'd',
    source_id: 's',
    role: 'snapshot',
    columns: [
      {
        name: 'status',
        label: '상태',
        type: 'string',
        role: 'code',
        description: '',
        source_description,
        proposed_no_value_marker: '_',
        proposed_no_value_share: 0.2,
        value_review_required: true,
        value_resolutions: [
          {
            value: '_',
            meaning: 'unknown',
            state: 'unresolved',
            basis: 'test',
            rule_id: 'approved-scope',
            source_conflict: source_description === 'Normal: _',
            claims: [{ meaning: 'unknown', text: source_description, method: 'user' }],
            join_policy: 'raw_equality',
            row_policy: 'preserve',
          },
        ],
      },
    ],
  } as TableKnowledge;
}
function Content({ snapshot }: { snapshot: KnowledgeSnapshot }) {
  const draft = useDraft()!;
  return (
    <>
      <NoValueBatchReview
        snapshot={snapshot}
        decisions={decisionsOf(proposalsOf(snapshot.tables, []), snapshot)}
      />
      <output aria-label="draft">{JSON.stringify(draft.changes)}</output>
    </>
  );
}
function App({ tables }: { tables: TableKnowledge[] }) {
  const snapshot = {
    project_id: 'p',
    version: 6,
    tables,
    metrics: [],
  } as unknown as KnowledgeSnapshot;
  return (
    <DraftProvider projectId="p" canApply>
      <Content snapshot={snapshot} />
    </DraftProvider>
  );
}

test('group selection can exclude a column, and only queues selected decisions', async () => {
  render(<App tables={[table('A'), table('B')]} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: /값 없음 표기 묶음 검토/ }));
  const dialog = screen.getByRole('dialog', { name: /근거별 검토/ });
  const checks = within(dialog).getAllByRole('checkbox');
  for (const check of checks) expect(check).not.toBeChecked();
  await user.click(within(dialog).getByRole('button', { name: '이 묶음 선택' }));
  await user.click(checks[1]); // explicit exception
  await user.click(within(dialog).getByRole('button', { name: '선택한 1개 결측으로 확인' }));
  expect(JSON.parse(screen.getByLabelText('draft').textContent!)).toEqual([
    { kind: 'column.update', table: 'A', column: 'status', no_value_marker: '_' },
    {
      kind: 'column.update',
      table: 'A',
      column: 'status',
      value_decision: {
        project_id: 'p',
        value: '_',
        meaning: 'missing',
        basis: 'test',
        rule_id: 'approved-scope',
        members: ['A.status'],
        evidence: 'Missing: _',
      },
    },
  ]);
  expect(JSON.parse(localStorage.getItem('knoria:draft:p')!).base).toBe(6);
});

test('source conflicts can only be rejected and changed evidence invalidates selection', async () => {
  const view = render(<App tables={[table('A', 'Normal: _')]} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: /값 없음 표기 묶음 검토/ }));
  await user.click(screen.getByRole('button', { name: '이 묶음 선택' }));
  expect(screen.getByRole('button', { name: '선택한 1개 결측으로 확인' })).toBeDisabled();
  expect(screen.getByRole('button', { name: '선택한 1개 제안 거절' })).toBeEnabled();
  view.rerender(<App tables={[table('A', 'Missing: _'), table('B', 'Missing: _')]} />);
  for (const check of screen.getAllByRole('checkbox')) expect(check).not.toBeChecked();
  expect(screen.getByRole('button', { name: '선택한 0개 결측으로 확인' })).toBeDisabled();
});

test('an explicitly selected cross-table scope stores one reusable convention', async () => {
  const a = table('A'),
    b = table('B');
  a.columns[0].value_resolutions![0].rule_id = '';
  b.columns[0].value_resolutions![0].rule_id = '';
  render(<App tables={[a, b]} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: /값 없음 표기 묶음 검토/ }));
  await user.selectOptions(screen.getByRole('combobox'), 'explicit-scope:s');
  await user.click(screen.getByRole('button', { name: '이 묶음 선택' }));
  await user.click(screen.getByRole('button', { name: '선택한 2개 결측으로 확인' }));
  const changes = JSON.parse(screen.getByLabelText('draft').textContent!);
  const conventions = changes.filter(
    (change: { value_decision?: unknown }) => change.value_decision,
  );
  expect(conventions).toHaveLength(2);
  expect(conventions[0].value_decision.rule_id).toBe(conventions[1].value_decision.rule_id);
  expect(conventions[0].value_decision.members).toEqual(['A.status', 'B.status']);
});

test('a queued decision with old evidence can be selected and reviewed again', async () => {
  const view = render(<App tables={[table('A')]} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: /값 없음 표기 묶음 검토/ }));
  await user.click(screen.getByRole('button', { name: '이 묶음 선택' }));
  await user.click(screen.getByRole('button', { name: '선택한 1개 결측으로 확인' }));
  expect(screen.getByRole('checkbox')).toBeDisabled();
  const changed = table('A');
  changed.columns[0].proposed_no_value_share = 0.8;
  view.rerender(<App tables={[changed]} />);
  expect(screen.getByRole('checkbox')).toBeEnabled();
  expect(screen.getByRole('checkbox')).not.toBeChecked();
  expect(screen.queryByText('초안에 담음')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '이 묶음 선택' }));
  await user.click(screen.getByRole('button', { name: '선택한 1개 제안 거절' }));
  expect(JSON.parse(screen.getByLabelText('draft').textContent!)).toEqual([
    { kind: 'column.update', table: 'A', column: 'status', declined_no_value_marker: '_' },
  ]);
  expect(screen.getByRole('checkbox')).toBeDisabled();
});
