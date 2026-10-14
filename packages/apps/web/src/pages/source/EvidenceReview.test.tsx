import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { EvidenceReview } from './EvidenceReview';
import { waitUntil } from '../../test-wait';

afterEach(() => vi.unstubAllGlobals());

function setup(canEdit = true, refuse = false, missing?: 'original' | 'analysis') {
  const sent: unknown[] = [];
  let retained = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/retain')) {
        sent.push(JSON.parse(String(init?.body)));
        if (refuse)
          return Response.json(
            { detail: '원문이 바뀌었습니다. 다시 검토하세요.' },
            { status: 409 },
          );
        retained = true;
        return Response.json({ version: 8 });
      }
      return Response.json({
        version: 7,
        source_revision: 3,
        complete: true,
        total: retained ? 0 : 1,
        next: null,
        needs_review: retained ? 0 : 1,
        definitions: retained
          ? []
          : [
              {
                target: 'term:active',
                label: '활성 고객',
                definition: '최근 7일 안에 결제한 고객',
                status: 'needs_review',
                ownership: 'document',
                available: 0,
                total: 1,
                review_id: 'a'.repeat(64),
                question: '확정할까요?',
                sources: [
                  {
                    reference: 'document:a#analysis-1/segment-0',
                    name: '고객 정의.md',
                    document_id: 'a',
                    analysis_version: 1,
                    state: missing ? 'missing' : 'withdrawn',
                    missing_part: missing,
                  },
                ],
              },
            ],
      });
    }),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <EvidenceReview projectId="p" canEdit={canEdit} />
    </QueryClientProvider>,
  );
  return sent;
}

test('shows the definition and withdrawn evidence before a reasoned personal confirmation', async () => {
  const sent = setup();
  await userEvent.click(screen.getByRole('button', { name: /원문 근거 검토/ }));
  expect(await screen.findByText('최근 7일 안에 결제한 고객')).toBeInTheDocument();
  expect(screen.getByText(/고객 정의.md.*문서 삭제됨/)).toBeInTheDocument();
  const confirm = screen.getByRole('button', { name: '현재 정의를 직접 확정' });
  expect(confirm).toBeDisabled();
  await userEvent.type(
    screen.getByLabelText('직접 확정하는 이유'),
    '담당자가 확인한 업무 정의입니다.',
  );
  await userEvent.click(confirm);
  await waitUntil(() =>
    expect(sent).toEqual([
      {
        target: 'term:active',
        review_id: 'a'.repeat(64),
        version: 7,
        source_revision: 3,
        reason: '담당자가 확인한 업무 정의입니다.',
      },
    ]),
  );
  expect(await screen.findByText('검토할 항목이 없습니다.')).toBeInTheDocument();
});

test('a stale decision stays visible with the refusal and entered reason', async () => {
  setup(true, true);
  await userEvent.click(screen.getByRole('button', { name: /원문 근거 검토/ }));
  const reason = await screen.findByLabelText('직접 확정하는 이유');
  await userEvent.type(reason, '유지합니다.');
  await userEvent.click(screen.getByRole('button', { name: '현재 정의를 직접 확정' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('원문이 바뀌었습니다.');
  expect(reason).toHaveValue('유지합니다.');
  expect(screen.getByText('최근 7일 안에 결제한 고객')).toBeInTheDocument();
});

test('viewers can inspect lost evidence without a confirmation control', async () => {
  setup(false);
  await userEvent.click(screen.getByRole('button', { name: /원문 근거 검토/ }));
  expect(await screen.findByText('최근 7일 안에 결제한 고객')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '현재 정의를 직접 확정' })).not.toBeInTheDocument();
});

test.each([
  ['original', '원문 없음'],
  ['analysis', '분석 결과 없음'],
] as const)('distinguishes missing %s objects', async (part, label) => {
  setup(false, false, part);
  await userEvent.click(screen.getByRole('button', { name: /원문 근거 검토/ }));
  expect(await screen.findByText(new RegExp(`고객 정의.md.*${label}`))).toBeInTheDocument();
});
