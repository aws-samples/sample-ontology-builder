import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { ConnectDatabaseDialog } from './ConnectDatabaseDialog';
import { waitUntil } from '../../test-wait';

type Handler = (body: unknown) => [number, unknown];

function serve(routes: Record<string, Handler>) {
  const calls: { path: string; body: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = url.replace(/^\/api/, '');
      if (path.endsWith('/athena-glue/trust')) {
        // Asked when the dialog opens; not one of the calls a test follows.
        return new Response(JSON.stringify({ external_id: 'knoria-p1' }), { status: 200 });
      }
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ path, body });
      const [status, payload] = routes[path](body);
      return new Response(JSON.stringify(payload), { status });
    }),
  );
  return calls;
}

function renderDialog(method: string | null = 'AWS Glue Data Catalog') {
  const saved = vi.fn();
  const csv = vi.fn();
  const closed = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ConnectDatabaseDialog
        projectId="p1"
        open
        onClose={closed}
        onSaved={saved}
        onChooseCsv={csv}
      />
    </QueryClientProvider>,
  );
  return { saved, csv, closed, chosen: method ? pick(method) : Promise.resolve() };
}

const pick = (method: string) =>
  userEvent.click(screen.getByRole('button', { name: new RegExp(method) }));

afterEach(() => vi.unstubAllGlobals());

const ROLE = 'arn:aws:iam::123456789012:role/DataAccess';

test('tests access, captures the chosen databases and opens the source', async () => {
  const calls = serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['dw', 'meta', 'x'] }],
    '/projects/p1/sources': () => [201, { id: 'source-1' }],
  });
  const { saved, chosen } = renderDialog();
  await chosen;
  // The External ID is Knoria's, for the customer's trust to name; nobody types it.
  expect(await screen.findByText('knoria-p1')).toBeInTheDocument();

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '연결 테스트' }));
  await userEvent.click(await screen.findByLabelText('dw'));
  await userEvent.click(screen.getByLabelText('meta'));
  await userEvent.type(screen.getByLabelText('소스 이름'), '게임 DW');
  await userEvent.type(screen.getByLabelText('쿼리 결과 위치'), 's3://results/');
  await userEvent.click(screen.getByRole('button', { name: '연결하고 가져오기' }));

  await waitUntil(() => expect(saved).toHaveBeenCalledWith('source-1'));
  expect(calls[1].body).toEqual({
    name: '게임 DW',
    config: {
      role_arn: ROLE,
      region: 'ap-northeast-2',
      table_bucket: '',
      catalog: '',
      databases: ['dw', 'meta'],
      workgroup: 'primary',
      output_location: 's3://results/',
      connection: 'glue',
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
  await renderDialog().chosen;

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
  await renderDialog().chosen;

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), 'not-an-arn');
  await userEvent.click(screen.getByRole('button', { name: '연결 테스트' }));

  expect(await screen.findByRole('alert')).toHaveTextContent('IAM 역할 ARN 형식이 아닙니다.');
});

test('changing the role discards databases found with the old one', async () => {
  serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['dw'] }],
  });
  await renderDialog().chosen;

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '연결 테스트' }));
  expect(await screen.findByLabelText('dw')).toBeInTheDocument();

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), 'x');
  expect(screen.queryByLabelText('dw')).toBeNull();
});

test('offers the ways to connect: a catalog opens its form, CSV its own dialog', async () => {
  const { csv, closed } = renderDialog(null);

  for (const name of ['AWS Glue Data Catalog', 'S3 Tables', 'JDBC', '커스텀 커넥터']) {
    expect(screen.getByRole('button', { name: new RegExp(name) })).toBeEnabled();
  }
  await pick('CSV 파일');
  expect(closed).toHaveBeenCalled();
  expect(csv).toHaveBeenCalled();
});

test('a JDBC database is connected through the Athena catalog made for it', async () => {
  const calls = serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['public'] }],
  });
  await renderDialog('JDBC').chosen;

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  expect(screen.getByRole('button', { name: '연결 테스트' })).toBeDisabled();
  await userEvent.type(screen.getByLabelText('Athena 카탈로그'), 'game_postgres');
  await userEvent.click(screen.getByRole('button', { name: '연결 테스트' }));

  expect(await screen.findByLabelText('public')).toBeInTheDocument();
  expect(calls[0].body).toMatchObject({ catalog: 'game_postgres', table_bucket: '' });
});

test('an S3 table bucket is connected through its namespaces', async () => {
  const calls = serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['games'] }],
  });
  await renderDialog('S3 Tables').chosen;

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  expect(screen.getByRole('button', { name: '연결 테스트' })).toBeDisabled();
  await userEvent.type(screen.getByLabelText('S3 테이블 버킷'), 'game-lake');
  await userEvent.click(screen.getByRole('button', { name: '연결 테스트' }));

  expect(await screen.findByText('2. 가져올 네임스페이스')).toBeInTheDocument();
  expect(calls[0].body).toMatchObject({ table_bucket: 'game-lake' });
  await userEvent.click(screen.getByRole('button', { name: '연결 방식' }));
  expect(screen.getByRole('button', { name: /AWS Glue Data Catalog/ })).toBeInTheDocument();
});
