import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { KnowledgeReviewTools } from './KnowledgeReviewTools';

afterEach(() => vi.unstubAllGlobals());

test('the tools say what a name is for, and what is not there to choose or compare', async () => {
  const definitions = { concepts: [{ name: 'order', label: '주문' }], relations: [], terms: [] };
  let context: object = { definitions, labels: [], next: null };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string) => {
      const path = new URL(raw, 'http://localhost').pathname;
      if (path.endsWith('/tools-context')) return Response.json(context);
      return Response.json({ revision: 1, policy: null });
    }),
  );
  const shown = () =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <KnowledgeReviewTools projectId="p" />
      </QueryClientProvider>,
    );
  const user = userEvent.setup();
  const { unmount } = shown();
  await user.click(screen.getByRole('button', { name: '평가·자동화·에셋' }));
  // A kind that holds nothing has no box; what cannot be evaluated yet is said.
  expect(await screen.findByRole('group', { name: '개념' })).toBeInTheDocument();
  expect(screen.queryByRole('group', { name: '관계' })).toBeNull();
  expect(screen.queryByRole('group', { name: '용어' })).toBeNull();
  expect(screen.getByText(/사람이 비교한 쌍이 아직 없어/)).toBeInTheDocument();
  expect(screen.getByLabelText('이름')).toHaveAccessibleDescription(
    /내려받는 파일과 아래 추천 평가/,
  );
  unmount();

  context = { definitions: { concepts: [], relations: [], terms: [] }, labels: [], next: null };
  shown();
  await user.click(screen.getByRole('button', { name: '평가·자동화·에셋' }));
  expect(await screen.findByText('내보낼 개념·관계·용어가 아직 없습니다.')).toBeInTheDocument();
  expect(screen.queryByRole('group')).toBeNull();
});

test('tools recover from a refused export after closing, reopening and rechecking access', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string) => {
      const path = new URL(raw, 'http://localhost').pathname;
      if (path.endsWith('/assets/export'))
        return Response.json({ detail: 'Export access withdrawn' }, { status: 404 });
      if (path.endsWith('/tools-context'))
        return Response.json({ definitions: {}, labels: [], next: null });
      if (path.endsWith('/automation')) return Response.json({ revision: 1, policy: null });
      return Response.json({});
    }),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <KnowledgeReviewTools projectId="p" />
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: '평가·자동화·에셋' }));
  await user.type(await screen.findByLabelText('이름'), 'Private package');
  await user.click(screen.getByRole('button', { name: '선택한 정의 다운로드' }));
  await screen.findByText('Export access withdrawn');
  expect(screen.queryByLabelText('이름')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '닫기' }));
  await user.click(screen.getByRole('button', { name: '평가·자동화·에셋' }));
  const dialog = screen.getByRole('dialog', { name: '평가·자동화·에셋' });
  await user.click(within(dialog).getByRole('button', { name: '다시 시도' }));
  expect(await within(dialog).findByLabelText('이름')).toHaveValue('Private package');
  expect(screen.queryByText('Export access withdrawn')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '선택한 정의 다운로드' })).toBeEnabled();
});
