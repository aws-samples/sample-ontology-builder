import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { ConnectDatabaseDialog } from './ConnectDatabaseDialog';
import { waitUntil } from '../../test-wait';
import { GIB, TIB } from '../../lib/budget';

const DEFAULT_BUDGET = {
  bytes: TIB,
  default_bytes: TIB,
  is_default: true,
  min_bytes: 10 * GIB,
  max_bytes: 10 * TIB,
};

const WORKER_ROLE = 'arn:aws:iam::123456789012:role/Knoria-acme2-Worker';

type Handler = (body: unknown) => [number, unknown];

function serve(routes: Record<string, Handler>) {
  const calls: { path: string; body: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = url.replace(/^\/api/, '');
      if (path.endsWith('/athena-glue/trust')) {
        // Asked when the dialog opens; not one of the calls a test follows.
        return new Response(
          JSON.stringify({ external_id: 'knoria-p1', worker_role_arn: WORKER_ROLE }),
          { status: 200 },
        );
      }
      if (path.endsWith('/source-context/capabilities')) {
        return new Response(JSON.stringify({ enabled: false, can_review: false }), { status: 200 });
      }
      if (!routes[path] && path.endsWith('/connections/discover')) {
        // This install does not make JDBC connections (managed-connection tests do).
        return new Response(JSON.stringify({ detail: 'not offered' }), { status: 404 });
      }
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ path, body });
      const [status, payload] = routes[path](body);
      const result =
        path.endsWith('/athena-glue/databases') && status === 200
          ? { analysis_budget: DEFAULT_BUDGET, can_manage_budget: true, ...(payload as object) }
          : payload;
      return new Response(JSON.stringify(result), { status });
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
  return {
    saved,
    csv,
    closed,
    chosen: method ? pick(method).then(() => pick('다른 AWS 계정')) : Promise.resolve(),
  };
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
  // The External ID and the role it admits are Knoria's, for the customer's trust to name;
  // nobody types them, both are there to copy.
  expect(await screen.findByText('knoria-p1')).toBeInTheDocument();
  expect(screen.getByText(WORKER_ROLE)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'ARN 복사' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'ID 복사' })).toBeInTheDocument();

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));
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
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));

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
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));

  expect(await screen.findByRole('alert')).toHaveTextContent('IAM 역할 ARN 형식이 아닙니다.');
});

test('changing the role discards databases found with the old one', async () => {
  serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['dw'] }],
  });
  await renderDialog().chosen;

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));
  expect(await screen.findByLabelText('dw')).toBeInTheDocument();

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), 'x');
  expect(screen.queryByLabelText('dw')).toBeNull();
});

test('offers the ways to connect: a catalog opens its form, CSV its own dialog', async () => {
  const { csv, closed } = renderDialog(null);

  // Four source choices and the dialog's close button.
  expect(screen.getAllByRole('button')).toHaveLength(5);
  for (const name of ['AWS Glue Data Catalog', 'S3 Tables', '관계형 DB', 'CSV 파일']) {
    expect(screen.getByRole('button', { name: new RegExp(name) })).toBeEnabled();
  }
  expect(screen.queryByRole('button', { name: /Athena 커넥터/ })).toBeNull();
  await pick('CSV 파일');
  expect(closed).toHaveBeenCalled();
  expect(csv).toHaveBeenCalled();
});

test('a JDBC database is connected through the Athena catalog made for it', async () => {
  const calls = serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['public'] }],
  });
  await renderDialog('관계형 DB').chosen;

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  expect(screen.getByRole('button', { name: '목록 가져오기' })).toBeDisabled();
  await userEvent.type(screen.getByLabelText('Athena 카탈로그'), 'game_postgres');
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));

  expect(await screen.findByLabelText('public')).toBeInTheDocument();
  expect(calls[0].body).toMatchObject({ catalog: 'game_postgres', table_bucket: '' });
});

test('an S3 table bucket is connected through its namespaces', async () => {
  const calls = serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['games'] }],
  });
  await renderDialog('S3 Tables').chosen;

  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  expect(screen.getByRole('button', { name: '목록 가져오기' })).toBeDisabled();
  await userEvent.type(screen.getByLabelText('S3 테이블 버킷'), 'game-lake');
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));

  expect(await screen.findByText('2. 가져올 네임스페이스')).toBeInTheDocument();
  expect(calls[0].body).toMatchObject({ table_bucket: 'game-lake' });
  await userEvent.click(screen.getByRole('button', { name: '이전' }));
  expect(screen.getByRole('button', { name: /현재 AWS 계정/ })).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '이전' }));
  expect(screen.getByRole('button', { name: /AWS Glue Data Catalog/ })).toBeInTheDocument();
});

test.each([
  ['AWS Glue Data Catalog', undefined, undefined],
  ['S3 Tables', 'S3 테이블 버킷', 'game-lake'],
  ['관계형 DB', 'Athena 카탈로그', 'postgres'],
])('connects %s in the current account without an IAM role', async (method, field, value) => {
  const calls = serve({
    '/projects/p1/sources/athena-glue/databases': () => [
      200,
      {
        databases: ['dw'],
        workgroup: 'ours',
        output_location: 's3://results/p1/',
      },
    ],
    '/projects/p1/sources': () => [201, { id: 'local-1' }],
  });
  const { saved } = renderDialog(null);
  await pick(method!);
  expect(screen.queryByLabelText('IAM 역할 ARN')).not.toBeInTheDocument();
  await pick('현재 AWS 계정');
  expect(screen.queryByLabelText('IAM 역할 ARN')).not.toBeInTheDocument();
  expect(screen.queryByText('External ID')).not.toBeInTheDocument();
  if (field) await userEvent.type(screen.getByLabelText(field), value!);
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));
  expect(await screen.findByLabelText('dw')).toBeChecked();
  expect(screen.getByLabelText('Athena workgroup')).toHaveValue('ours');
  expect(screen.getByLabelText('쿼리 결과 위치')).toHaveValue('s3://results/p1/');
  expect(screen.getByLabelText('쿼리 결과 위치')).toHaveAttribute('readonly');
  await userEvent.type(screen.getByLabelText('소스 이름'), '내 데이터');
  await userEvent.click(screen.getByRole('button', { name: '연결하고 가져오기' }));
  await waitUntil(() => expect(saved).toHaveBeenCalledWith('local-1'));
  expect(calls[1].body).toMatchObject({
    config: {
      account_mode: 'current',
      role_arn: '',
      databases: ['dw'],
      workgroup: 'ours',
      output_location: 's3://results/p1/',
    },
  });
});

test('changing accounts clears a successful connection and its database selection', async () => {
  serve({
    '/projects/p1/sources/athena-glue/databases': () => [
      200,
      {
        databases: ['dw'],
        workgroup: 'ours',
        output_location: 's3://results/p1/',
      },
    ],
  });
  renderDialog(null);
  await pick('AWS Glue Data Catalog');
  await pick('현재 AWS 계정');
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));
  expect(await screen.findByLabelText('dw')).toBeChecked();
  await pick('이전');
  await pick('다른 AWS 계정');
  expect(screen.getByLabelText('IAM 역할 ARN')).toHaveValue('');
  expect(screen.queryByLabelText('dw')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: '목록 가져오기' })).toBeDisabled();
});

test('refreshing the database list keeps valid selections and drops removed databases', async () => {
  let databases = ['dw', 'meta', 'old'];
  serve({ '/projects/p1/sources/athena-glue/databases': () => [200, { databases }] });
  await renderDialog().chosen;
  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));
  await userEvent.click(await screen.findByLabelText('dw'));
  await userEvent.click(screen.getByLabelText('old'));
  databases = ['dw', 'meta', 'new'];
  await userEvent.click(screen.getByRole('button', { name: '목록 새로고침' }));
  expect(await screen.findByLabelText('new')).not.toBeChecked();
  expect(screen.getByLabelText('dw')).toBeChecked();
  expect(screen.queryByLabelText('old')).not.toBeInTheDocument();
  expect(screen.getByText('전체 3개 · 1개 선택')).toBeInTheDocument();
});

test('sets the initial analysis budget in the create request and blocks out-of-range values', async () => {
  const calls = serve({
    '/projects/p1/sources/athena-glue/databases': () => [
      200,
      {
        databases: ['dw'],
        analysis_budget: { ...DEFAULT_BUDGET, bytes: 2 * TIB, default_bytes: 2 * TIB },
      },
    ],
    '/projects/p1/sources': () => [201, { id: 'budget-source' }],
  });
  const { saved, chosen } = renderDialog();
  await chosen;
  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));
  const amount = await screen.findByLabelText('한 번의 분석이 읽을 수 있는 양');
  expect(amount).toHaveValue(2);
  expect(screen.getByLabelText('단위')).toHaveValue('TiB');
  expect(screen.getByText(/첫 분석부터 적용/)).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText('소스 이름'), '예산 지정');
  await userEvent.type(screen.getByLabelText('쿼리 결과 위치'), 's3://results/');
  await userEvent.clear(amount);
  expect(screen.getByRole('button', { name: '연결하고 가져오기' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: '100 GiB' }));
  await userEvent.clear(amount);
  await userEvent.type(amount, '9');
  expect(screen.getByRole('button', { name: '연결하고 가져오기' })).toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: '500 GiB' }));
  await userEvent.click(screen.getByRole('button', { name: '연결하고 가져오기' }));
  await waitUntil(() => expect(saved).toHaveBeenCalledWith('budget-source'));
  expect(calls.at(-1)?.body).toMatchObject({ analysis_budget_bytes: 500 * GIB });
});

test('returning to the deployment default omits a source-specific budget', async () => {
  const calls = serve({
    '/projects/p1/sources/athena-glue/databases': () => [200, { databases: ['dw'] }],
    '/projects/p1/sources': () => [201, { id: 'default-source' }],
  });
  const { saved, chosen } = renderDialog();
  await chosen;
  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));
  await userEvent.click(await screen.findByRole('button', { name: '500 GiB' }));
  await userEvent.click(screen.getByRole('button', { name: '기본값으로 (1 TiB)' }));
  await userEvent.type(screen.getByLabelText('소스 이름'), '기본 예산');
  await userEvent.type(screen.getByLabelText('쿼리 결과 위치'), 's3://results/');
  await userEvent.click(screen.getByRole('button', { name: '연결하고 가져오기' }));
  await waitUntil(() => expect(saved).toHaveBeenCalledWith('default-source'));
  expect(calls.at(-1)?.body).not.toHaveProperty('analysis_budget_bytes');
});

test('an editor sees the default budget without controls to change it', async () => {
  serve({
    '/projects/p1/sources/athena-glue/databases': () => [
      200,
      { databases: ['dw'], can_manage_budget: false },
    ],
  });
  await renderDialog().chosen;
  await userEvent.type(screen.getByLabelText('IAM 역할 ARN'), ROLE);
  await userEvent.click(screen.getByRole('button', { name: '목록 가져오기' }));
  expect(await screen.findByText(/프로젝트 소유자만 바꿀 수 있습니다/)).toBeInTheDocument();
  expect(screen.queryByLabelText('한 번의 분석이 읽을 수 있는 양')).not.toBeInTheDocument();
});
