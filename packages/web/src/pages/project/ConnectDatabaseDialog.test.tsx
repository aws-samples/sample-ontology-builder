import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, vi } from 'vitest';
import { ConnectDatabaseDialog } from './ConnectDatabaseDialog';

type Handler = (body: unknown) => [number, unknown];

function serve(routes: Record<string, Handler>) {
  const calls: { path: string; body: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = url.replace(/^\/api/, '');
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ path, body });
      const [status, payload] = routes[path](body);
      return new Response(JSON.stringify(payload), { status });
    }),
  );
  return calls;
}

function renderDialog() {
  const router = createMemoryRouter(
    [
      { path: '/', element: <ConnectDatabaseDialog projectId="p1" open onClose={() => {}} /> },
      { path: '/projects/:projectId/sources/:sourceId', element: <p>source page</p> },
    ],
    { initialEntries: ['/'] },
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

afterEach(() => vi.unstubAllGlobals());

const ROLE = 'arn:aws:iam::123456789012:role/DataAccess';

test('tests access, captures the chosen databases and opens the source', async () => {
  const calls = serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['dw', 'meta', 'x'] }],
    '/projects/p1/sources': () => [201, { id: 'source-1' }],
  });
  const router = renderDialog();

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '연결 테스트' }));
  await userEvent.click(await screen.findByLabelText('dw'));
  await userEvent.click(screen.getByLabelText('meta'));
  await userEvent.type(screen.getByLabelText('소스 이름'), '게임 DW');
  await userEvent.type(screen.getByLabelText('쿼리 결과 위치'), 's3://results/');
  await userEvent.click(screen.getByRole('button', { name: '연결하고 가져오기' }));

  expect(await screen.findByText('source page')).toBeInTheDocument();
  expect(router.state.location.pathname).toBe('/projects/p1/sources/source-1');
  expect(calls[1].body).toEqual({
    name: '게임 DW',
    config: {
      role_arn: ROLE,
      region: 'ap-northeast-2',
      external_id: '',
      databases: ['dw', 'meta'],
      workgroup: 'primary',
      output_location: 's3://results/',
    },
  });
});

test('shows why access failed', async () => {
  serve({
    '/projects/p1/sources/athena-glue/databases': () => [
      422,
      { detail: '고객 역할에 접속하지 못했습니다. AccessDenied: not authorized' },
    ],
  });
  renderDialog();

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '연결 테스트' }));

  expect(await screen.findByRole('alert')).toHaveTextContent('AccessDenied');
});

test('shows validation messages instead of raw error objects', async () => {
  serve({
    '/projects/p1/sources/athena-glue/databases': () => [
      422,
      { detail: [{ msg: 'Value error, IAM 역할 ARN 형식이 아닙니다.' }] },
    ],
  });
  renderDialog();

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), 'not-an-arn');
  await userEvent.click(screen.getByRole('button', { name: '연결 테스트' }));

  expect(await screen.findByRole('alert')).toHaveTextContent('IAM 역할 ARN 형식이 아닙니다.');
});

test('changing the role discards databases found with the old one', async () => {
  serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['dw'] }],
  });
  renderDialog();

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '연결 테스트' }));
  expect(await screen.findByLabelText('dw')).toBeInTheDocument();

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), 'x');
  expect(screen.queryByLabelText('dw')).toBeNull();
});
