import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { overlapping, type ChangeSet } from '../../lib/knowledge';
import { ImpactView } from './ImpactView';
import { VersionChanges } from './VersionChanges';
import i18n from '../../i18n';
import { waitUntil } from '../../test-wait';

afterEach(() => vi.unstubAllGlobals());

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

test('a confirmed question that would answer differently holds applying until it is meant', async () => {
  const sent: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (_url.includes('/evaluations/latest?')) return Response.json(null);
      sent.push(JSON.parse(String(init?.body)));
      return Response.json({
        base_version: 7,
        reached: [
          { kind: 'metric', id: 'dw.sales.rows', label: '결제 건수', how: 'removed', through: '' },
        ],
        reached_total: 1,
        questions_read: 12,
        counts: { same: 11, changes: 0, breaks: 1, mends: 0 },
        differing: [
          {
            question_id: 'q1',
            question: '어제 결제 건수',
            confirmed: true,
            how: 'breaks',
            before_sql: 'SELECT 1',
            after_sql: '',
            error: '없는 지표',
            compared: null,
          },
        ],
        safe: false,
        impact_token: 'read-7',
      });
    }),
  );
  const allowed = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <ImpactView projectId="p1" changes={[]} applies={['change-1']} onAllowed={allowed} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('어제 결제 건수')).toBeInTheDocument();
  expect(screen.getByText('적용하면 (v8)')).toBeInTheDocument();
  expect(sent[0]).toEqual({ changes: [], applies: ['change-1'], run: true });
  expect(allowed).toHaveBeenLastCalledWith(false);
  await userEvent.click(screen.getByRole('checkbox'));
  expect(allowed).toHaveBeenLastCalledWith(true);
});

test('changed metric displays its stored English name and switches back to Korean', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      Response.json(
        url.includes('/evaluations/latest?')
          ? null
          : {
              base_version: 4,
              reached: [
                {
                  kind: 'metric',
                  id: 'payment.total',
                  label: '총 결제 금액',
                  labels: { en: 'Total payment amount' },
                  how: 'changed',
                },
              ],
              reached_total: 1,
              questions_read: 0,
              counts: { same: 0, changes: 0, breaks: 0, mends: 0 },
              differing: [],
              safe: false,
            },
      ),
    ),
  );
  await i18n.changeLanguage('en');
  try {
    render(
      <QueryClientProvider client={client()}>
        <ImpactView projectId="p1" changes={[]} />
      </QueryClientProvider>,
    );
    const badge = await screen.findByRole('listitem');
    expect(badge).toHaveTextContent('Total payment amount');
    expect(badge).not.toHaveTextContent('총 결제 금액');
    await act(() => i18n.changeLanguage('ko'));
    expect(badge).toHaveTextContent('총 결제 금액');
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('no reference questions is unverified even when a legacy response calls it safe', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({
        base_version: 1,
        reached: [],
        reached_total: 0,
        questions_read: 0,
        confirmed_read: 0,
        results_compared: 0,
        results_unchecked: 0,
        counts: { same: 0, changes: 0, breaks: 0, mends: 0 },
        differing: [],
        safe: true,
        impact_token: 'read1',
      }),
    ),
  );
  const allowed = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <ImpactView projectId="p1" changes={[]} onAllowed={allowed} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('기존 답변을 비교할 확인 기록이 없습니다.')).toBeInTheDocument();
  expect(
    screen.getByRole('checkbox', { name: '과거 답변과 비교하지 않고 이 변경을 반영합니다.' }),
  ).not.toBeChecked();
  expect(document.querySelector('.impact-coverage')).toBeNull();
  expect(allowed).toHaveBeenLastCalledWith(false);
  expect(screen.queryByText('확인한 계산식·결과에서 차이가 없습니다.')).toBeNull();
});

test('a version tells what it changed, and an editor goes back to it after confirming', async () => {
  const posted: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        posted.push(url);
        return Response.json({ version: 9 });
      }
      return Response.json({
        version: { version: 5, origin: 'change:c1' },
        previous: 4,
        sources: [
          { id: 'c1', title: "문서 'memo.md'에서 제안", origin: 'document:d1', author: 'bob' },
        ],
        reached: [{ kind: 'term', id: 'NPU', label: 'NPU', how: 'added', through: '' }],
      });
    }),
  );
  const restored = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <VersionChanges projectId="p1" version={5} current={8} canEdit onSettled={restored} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/문서 'memo.md'에서 제안/)).toBeInTheDocument();
  expect(screen.getByText(/NPU/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: /v5로 되돌리기/ }));
  expect(posted).toEqual([]);
  await userEvent.click(screen.getByRole('button', { name: '되돌리기' }));
  await waitUntil(() => expect(restored).toHaveBeenCalledWith(9));
  expect(posted).toEqual(['/api/projects/p1/knowledge/versions/5/restore']);
});

const candidateImpact = (held: boolean) => ({
  base_version: 8,
  impact_token: 'candidate-9',
  reached: [],
  reached_total: 0,
  questions_read: 3,
  confirmed_read: 1,
  counts: { same: held ? 2 : 3, changes: 0, breaks: held ? 1 : 0, mends: 0 },
  differing: held
    ? [
        {
          question_id: 'q1',
          question: '어제 결제 건수',
          confirmed: true,
          how: 'breaks',
          before_sql: 'SELECT 1',
          after_sql: '',
          error: '없는 지표',
          compared: null,
        },
      ]
    : [],
  safe: !held,
});

function candidateChanges(
  posted: { url: string; body: unknown }[],
  refused?: string,
  held = false,
) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.includes('/evaluations/latest?')) return Response.json(null);
      if (url.endsWith('/knowledge/impact')) {
        posted.push({ url, body: JSON.parse(String(init?.body)) });
        return Response.json(candidateImpact(held));
      }
      if (init?.method === 'POST') {
        posted.push({ url, body: JSON.parse(String(init.body)) });
        if (refused) return Response.json({ detail: refused }, { status: 409 });
        return Response.json({
          version: 9,
          status: url.endsWith('/promote') ? 'published' : 'discarded',
        });
      }
      return Response.json({
        version: { version: 9, origin: 'analysis-1', status: 'candidate', decisions: [] },
        previous: 8,
        sources: [],
        reached: [{ kind: 'term', id: 'NPU', label: 'NPU', how: 'added', through: '' }],
      });
    }),
  );
}

test('a candidate is read against the current version and applied with a reason', async () => {
  const user = userEvent.setup();
  const posted: { url: string; body: unknown }[] = [];
  candidateChanges(posted);
  const settled = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <VersionChanges projectId="p1" version={9} current={8} canEdit onSettled={settled} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/NPU/)).toBeInTheDocument();
  expect(screen.getByText('후보 · 검토 대기')).toBeInTheDocument();
  expect(screen.getByText('지금 지식 v8에 적용하면 바뀌는 것입니다')).toBeInTheDocument();
  // A candidate never was the knowledge: it is applied, not gone back to.
  expect(screen.queryByRole('button', { name: /v9로 되돌리기/ })).toBeNull();

  await user.click(screen.getByRole('button', { name: '적용' }));
  expect(screen.getByText(/후보 v9을 지금 지식\(v8\) 대신 적용합니다/)).toBeInTheDocument();
  expect(screen.getByRole('textbox', { name: '이유 (선택)' })).toHaveValue('검토 후 적용');
  // What applying it would do is read first, as for any change: applied on that reading.
  const apply = screen.getByRole('button', { name: 'v9 적용' });
  await waitUntil(() => expect(apply).toBeEnabled());
  await user.click(apply);
  await waitUntil(() => expect(settled).toHaveBeenCalledWith(9));
  // (Settled, the knowledge is read again: what follows is not this decision's.)
  expect(posted.slice(0, 2)).toEqual([
    {
      url: '/api/projects/p1/knowledge/impact',
      body: { changes: [], applies: [], run: true, candidate: 9 },
    },
    {
      url: '/api/projects/p1/knowledge/versions/9/promote',
      body: { reason: '검토 후 적용', base_version: 8, impact_token: 'candidate-9' },
    },
  ]);
});

test('a candidate that breaks a confirmed answer is applied only once the person says it is meant', async () => {
  const user = userEvent.setup();
  const posted: { url: string; body: unknown }[] = [];
  candidateChanges(posted, undefined, true);
  const settled = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <VersionChanges projectId="p1" version={9} current={8} canEdit onSettled={settled} />
    </QueryClientProvider>,
  );
  await user.click(await screen.findByRole('button', { name: '적용' }));
  expect(await screen.findByText('어제 결제 건수')).toBeInTheDocument();
  const apply = screen.getByRole('button', { name: 'v9 적용' });
  expect(apply).toBeDisabled();
  await user.click(screen.getByRole('checkbox'));
  await waitUntil(() => expect(apply).toBeEnabled());
  await user.click(apply);
  await waitUntil(() => expect(settled).toHaveBeenCalledWith(9));
  expect(posted.find((p) => p.url.endsWith('/promote'))).toEqual({
    url: '/api/projects/p1/knowledge/versions/9/promote',
    body: {
      reason: '검토 후 적용',
      base_version: 8,
      impact_token: 'candidate-9',
      acknowledge_unverified: true,
    },
  });
});

test('a candidate is discarded with the reason written, or the default when left empty', async () => {
  const user = userEvent.setup();
  const posted: { url: string; body: unknown }[] = [];
  candidateChanges(posted);
  const settled = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <VersionChanges projectId="p1" version={9} current={8} canEdit onSettled={settled} />
    </QueryClientProvider>,
  );
  await user.click(await screen.findByRole('button', { name: '버리기' }));
  expect(screen.getByText(/후보 v9을 버립니다/)).toBeInTheDocument();
  const reason = screen.getByRole('textbox', { name: '이유 (선택)' });
  await user.clear(reason);
  // Cancelled, nothing is sent.
  await user.click(screen.getByRole('button', { name: '취소' }));
  expect(posted).toEqual([]);
  await user.click(screen.getByRole('button', { name: '버리기' }));
  await user.clear(screen.getByRole('textbox', { name: '이유 (선택)' }));
  await user.click(screen.getByRole('button', { name: '버리기' }));
  // The active version stays: what was looked at is done with.
  await waitUntil(() => expect(settled).toHaveBeenCalledWith(8));
  expect(posted).toEqual([
    { url: '/api/projects/p1/knowledge/versions/9/discard', body: { reason: '검토 후 버림' } },
  ]);
});

test('a candidate the API will not apply says why and stays', async () => {
  const user = userEvent.setup();
  const posted: { url: string; body: unknown }[] = [];
  candidateChanges(posted, '후보 v9은(는) v7에서 만들어졌고, 그 뒤 지금 지식 v8이 적용되었습니다.');
  const settled = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <VersionChanges projectId="p1" version={9} current={8} canEdit onSettled={settled} />
    </QueryClientProvider>,
  );
  await user.click(await screen.findByRole('button', { name: '적용' }));
  const apply = screen.getByRole('button', { name: 'v9 적용' });
  await waitUntil(() => expect(apply).toBeEnabled());
  await user.click(apply);
  expect(await screen.findByRole('alert')).toHaveTextContent('v7에서 만들어졌고');
  expect(settled).not.toHaveBeenCalled();
});

test('a viewer reads a candidate but is offered nothing to decide', async () => {
  candidateChanges([]);
  render(
    <QueryClientProvider client={client()}>
      <VersionChanges projectId="p1" version={9} current={8} canEdit={false} onSettled={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/NPU/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '적용' })).toBeNull();
  expect(screen.queryByRole('button', { name: '버리기' })).toBeNull();
});

test('a version applied from review says when and why', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({
        version: {
          version: 9,
          origin: 'analysis-1',
          status: 'published',
          decisions: [
            { action: 'promote', by: 'alice', at: '2026-10-12T03:00:00Z', reason: '검토 후 적용' },
          ],
        },
        previous: 8,
        sources: [],
        reached: [],
      }),
    ),
  );
  render(
    <QueryClientProvider client={client()}>
      <VersionChanges projectId="p1" version={9} current={9} canEdit onSettled={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/적용 · 검토 후 적용/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '적용' })).toBeNull();
});

test('waiting change sets that say the same thing are found together', () => {
  const set = (id: string, term: string): ChangeSet => ({
    id,
    title: id,
    changes: [{ kind: 'term.remove', term }],
    status: 'pending',
    author: 'a',
    created_at: '',
    base_version: 1,
    applied_version: null,
    decided_by: null,
  });
  expect(
    overlapping([set('a', 'NPU'), set('b', 'ARPPU'), set('c', 'NPU')]).map((s) => s.id),
  ).toEqual(['a', 'c']);
});

test('the results are compared from the start, grouped, and those not counted can be compared again', async () => {
  const runs: boolean[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.includes('/evaluations/latest?')) return Response.json(null);
      const { run } = JSON.parse(String(init?.body));
      runs.push(run);
      const counted = runs.length > 1;
      return Response.json({
        base_version: 1,
        impact_token: 'same-input',
        reached: [],
        reached_total: 0,
        questions_read: 1,
        confirmed_read: 1,
        safe: false,
        counts: { same: 0, changes: 1, breaks: 0, mends: 0 },
        results: counted
          ? { same: 0, differs: 1, unchecked: 0, breaks: 0 }
          : { same: 0, differs: 0, unchecked: 1, breaks: 0 },
        differing: [
          {
            question_id: 'q',
            question: '매출은?',
            confirmed: true,
            how: 'changes',
            before_sql: 'SELECT 1',
            after_sql: 'SELECT 2',
            // The first reading ran out of time before this one was counted.
            compared: counted
              ? { columns: ['n'], before: [['1']], after: [['2']], same: false, error: '' }
              : {
                  columns: [],
                  before: [],
                  after: [],
                  same: null,
                  error: '시간 안에 세지 못했습니다.',
                },
          },
        ],
      });
    }),
  );
  const allowed = vi.fn();
  render(
    <QueryClientProvider client={client()}>
      <ImpactView projectId="p" changes={[]} onAllowed={allowed} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('못 셈 1')).toBeInTheDocument();
  expect(runs).toEqual([true]);
  await userEvent.click(screen.getByRole('checkbox'));
  await waitUntil(() => expect(allowed).toHaveBeenLastCalledWith(true));
  // A new reading of the results: consent given to the earlier one does not carry over.
  await userEvent.click(screen.getByRole('button', { name: '못 센 결과 다시 비교' }));
  await waitUntil(() => expect(document.querySelector('.impact-diff')).toHaveTextContent('1 → 2'));
  expect(screen.getByText('달라짐 1')).toBeInTheDocument();
  expect(runs).toEqual([true, true]);
  expect(screen.getByRole('checkbox')).not.toBeChecked();
  expect(allowed).toHaveBeenLastCalledWith(false);
  expect(screen.queryByRole('button', { name: '못 센 결과 다시 비교' })).toBeNull();
});

test('an informational impact view has no ineffective consent checkbox', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      Response.json(
        url.includes('/evaluations/latest?')
          ? null
          : {
              base_version: 1,
              impact_token: 'read-only',
              reached: [],
              reached_total: 0,
              questions_read: 0,
              counts: { same: 0, changes: 0, breaks: 0, mends: 0 },
              differing: [],
              safe: false,
            },
      ),
    ),
  );
  render(
    <QueryClientProvider client={client()}>
      <ImpactView projectId="p" changes={[]} />
    </QueryClientProvider>,
  );
  await screen.findByText('기존 답변을 비교할 확인 기록이 없습니다.');
  expect(screen.queryByRole('checkbox')).toBeNull();
});

test('a question a reference case keeps is named as one where it is not confirmed', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      Response.json(
        url.includes('/evaluations/latest?')
          ? null
          : {
              base_version: 1,
              impact_token: 't',
              reached: [],
              reached_total: 0,
              questions_read: 1,
              confirmed_read: 1,
              counts: { same: 0, changes: 0, breaks: 1, mends: 0 },
              differing: [
                {
                  question_id: 'q',
                  question: '전체 건수',
                  confirmed: false,
                  referenced: true,
                  how: 'breaks',
                  before_sql: 'SELECT 1',
                  after_sql: '',
                  error: '없는 지표',
                  compared: null,
                },
              ],
              safe: false,
            },
      ),
    ),
  );
  render(
    <QueryClientProvider client={client()}>
      <ImpactView projectId="p" changes={[]} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('기준 질문')).toBeInTheDocument();
  expect(screen.queryByText('확인된 질문')).toBeNull();
});
