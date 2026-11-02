import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { keys } from '../../lib/query-keys';
import { setRealtimeEnabled } from '../../lib/realtime';
import { RealtimeProvider, useProjectAccessEpoch, useRealtimeQuery } from '../../lib/useRealtime';
import { liveRealtime, TICKET } from '../../test-realtime';
import { KnowledgeReviewInbox } from './KnowledgeReviewInbox';
import { DecisionInbox } from './DecisionInbox';

vi.mock('../source/EvidenceReview', () => ({ EvidenceReview: () => null }));
vi.mock('./KnowledgeReviewTools', () => ({ KnowledgeReviewTools: () => null }));
vi.mock('../documents/DocumentDetail', () => ({
  DocumentDetail: () => <p>Restricted original document</p>,
}));

afterEach(() => {
  cleanup();
  setRealtimeEnabled(false);
  vi.unstubAllGlobals();
});

function WatchProject() {
  useRealtimeQuery('p', 'knowledge', keys.knowledge.active('p'));
  const epoch = useProjectAccessEpoch('p');
  return <output data-testid="access-epoch">{epoch}</output>;
}

function setup({ live = false, decisions = false } = {}) {
  let denied = 0;
  let deniedPath = '';
  const realtime = live ? liveRealtime() : undefined;
  const item = {
    id: 'root',
    question: 'Restricted case question',
    target: 'Restricted case',
    revision: 1,
    state: 'open',
    candidates: 1,
  };
  const candidate = {
    id: 'candidate',
    label: 'Restricted candidate',
    status: 'open',
    semantic_revision: 1,
    support_revision: 1,
    supports: 1,
    contradictions: 0,
    value: { description: 'Restricted candidate meaning' },
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string) => {
      const path = new URL(raw, 'http://localhost').pathname;
      if (path.endsWith('/realtime/ticket')) return Response.json(TICKET);
      if (denied && (!deniedPath || path.endsWith(deniedPath)))
        return Response.json({ detail: 'Access withdrawn' }, { status: denied });
      if (path.endsWith('/cases')) return Response.json({ items: [item], next: null });
      if (path.endsWith('/cases/root'))
        return Response.json({ case: item, candidates: [candidate], next: null });
      if (path.endsWith('/candidates/candidate/sources'))
        return Response.json({
          items: [
            {
              observation_id: 'observation',
              source_id: 'source',
              availability: [
                {
                  reference: 'document:secret',
                  name: 'Restricted evidence',
                  document_id: 'secret',
                  state: 'available',
                },
              ],
            },
          ],
          next: null,
        });
      if (path.endsWith('/knowledge/decisions')) {
        const decision = {
          id: 'decision',
          title: 'Restricted decision',
          reason: 'Restricted decision reason',
          members: [],
          kind: 'proposals',
          impact: 'unknown',
          basis: 'basis',
          state: 'open',
          state_revision: 0,
          assignee: '',
        };
        return Response.json({
          items: [
            {
              ...decision,
              group: {
                id: 'prefilled',
                count: 2,
                members: ['table'],
                preview: {
                  items: [
                    decision,
                    { ...decision, id: 'second', title: 'Restricted second decision' },
                  ],
                  total: 2,
                  next: null,
                },
              },
            },
          ],
          total: 1,
          next: null,
        });
      }
      return Response.json({ items: [], next: null });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RealtimeProvider>
        {live && <WatchProject />}
        {decisions ? (
          <DecisionInbox projectId="p" canEdit onClose={() => {}} onOpen={() => {}} />
        ) : (
          <KnowledgeReviewInbox projectId="p" canEdit />
        )}
      </RealtimeProvider>
    </QueryClientProvider>,
  );
  return {
    client,
    realtime,
    deny(status: number, path = '') {
      denied = status;
      deniedPath = path;
    },
  };
}

async function openReview() {
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: /^Restricted case/ }));
  await user.click(await screen.findByRole('radio', { name: 'Restricted candidate meaning' }));
  await user.type(screen.getByLabelText('판단 이유'), 'Private selection notes');
  const detail = screen.getByRole('article', { name: '판단 상세' });
  await user.click(within(detail).getAllByRole('button', { name: '원문 근거' })[0]);
  const sources = await screen.findByRole('complementary', { name: '원문 근거' });
  await user.click(await within(sources).findByRole('button', { name: '원문 근거' }));
  await screen.findByText('Restricted original document');
}

test.each([401, 403, 404])(
  'a %s list refresh removes the cached review, selection and opened source',
  async (status) => {
    const { client, deny } = setup();
    await openReview();
    deny(status, '/cases');
    await act(() => client.invalidateQueries({ queryKey: keys.review.cases('p') }));
    expect(await screen.findByText('Access withdrawn')).toBeInTheDocument();
    expect(screen.queryByText('Restricted original document')).not.toBeInTheDocument();
    expect(screen.queryByRole('radio')).not.toBeInTheDocument();
    expect(screen.queryByDisplayValue('Private selection notes')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Restricted case/ })).not.toBeInTheDocument();
  },
);

test('a forbidden detail refresh hides the candidate and the document opened from it', async () => {
  const { client, deny } = setup();
  await openReview();
  deny(403, '/cases/root');
  await act(() => client.invalidateQueries({ queryKey: keys.review.case('p', 'root') }));
  expect(await screen.findByText('Access withdrawn')).toBeInTheDocument();
  expect(screen.queryByText('Restricted original document')).not.toBeInTheDocument();
  expect(screen.queryByRole('radio')).not.toBeInTheDocument();
  expect(screen.queryByDisplayValue('Private selection notes')).not.toBeInTheDocument();
});

test('retrying after a refused mutation restores the review after access is granted again', async () => {
  const { deny } = setup();
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: /^Restricted case/ }));
  await user.click(await screen.findByRole('radio', { name: 'Restricted candidate meaning' }));
  await user.type(screen.getByLabelText('판단 이유'), 'Checked the source');
  deny(403, '/cases/root/decisions');
  await user.click(screen.getByRole('button', { name: '선택한 정의 검토' }));
  await screen.findByText('Access withdrawn');
  expect(screen.queryByRole('radio')).not.toBeInTheDocument();
  deny(0);
  await user.click(screen.getByRole('button', { name: '다시 시도' }));
  expect(
    await screen.findByRole('radio', { name: 'Restricted candidate meaning' }),
  ).toBeInTheDocument();
  expect(screen.queryByText('Access withdrawn')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '선택한 정의 검토' })).toBeEnabled();
});

test('a data-scope event clears review caches and local choices while canEdit stays true', async () => {
  const { client, realtime, deny } = setup({ live: true });
  await waitFor(() => expect(realtime!.sockets).toHaveLength(1));
  await act(async () => realtime!.open());
  await waitFor(() => expect(screen.getByTestId('access-epoch')).toHaveTextContent('1'));
  await openReview();
  client.setQueryData(keys.review.cases('other'), { items: ['other project'] });
  deny(403);
  await act(async () => realtime!.sockets[0].receive({ type: 'access_changed', project_id: 'p' }));
  await screen.findByText('Access withdrawn');
  expect(screen.queryByText('Restricted original document')).not.toBeInTheDocument();
  expect(screen.queryByRole('radio')).not.toBeInTheDocument();
  expect(screen.queryByDisplayValue('Private selection notes')).not.toBeInTheDocument();
  for (const query of client.getQueryCache().findAll({ queryKey: keys.review.all('p') }))
    expect(query.state.data).toBeUndefined();
  expect(client.getQueryData(keys.review.cases('other'))).toEqual({ items: ['other project'] });
});

test('a new authority discards a managed decision even when its next read succeeds', async () => {
  const { realtime } = setup({ live: true, decisions: true });
  await waitFor(() => expect(realtime!.sockets).toHaveLength(1));
  await act(async () => realtime!.open());
  await waitFor(() => expect(screen.getByTestId('access-epoch')).toHaveTextContent('1'));
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: '보류·담당자 관리' }));
  await user.type(screen.getByLabelText('판단 이유'), 'Private management notes');
  await act(async () => realtime!.sockets[0].receive({ type: 'access_changed', project_id: 'p' }));
  await screen.findByRole('heading', { name: 'Restricted decision' });
  expect(screen.queryByDisplayValue('Private management notes')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('판단 이유')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '보류·담당자 관리' }));
  expect(screen.getByLabelText('판단 이유')).toHaveValue('');
});

test('a scope change removes prefilled groups instead of restoring their initial data', async () => {
  const { client, realtime, deny } = setup({ live: true, decisions: true });
  await waitFor(() => expect(realtime!.sockets).toHaveLength(1));
  await act(async () => realtime!.open());
  await waitFor(() => expect(screen.getByTestId('access-epoch')).toHaveTextContent('1'));
  await userEvent.click(
    await screen.findByRole('button', { name: /^Restricted second decision ·/ }),
  );
  const groupKey = keys.decisions('p', 'group-members', 'prefilled', 'open', '');
  expect(client.getQueryData(groupKey)).toBeDefined();
  deny(403);
  await act(async () => realtime!.sockets[0].receive({ type: 'access_changed', project_id: 'p' }));
  await screen.findByText('Access withdrawn');
  expect(client.getQueryData(groupKey)).toBeUndefined();
  expect(screen.queryByRole('article')).not.toBeInTheDocument();
  expect(screen.queryByText('Restricted second decision')).not.toBeInTheDocument();
});
