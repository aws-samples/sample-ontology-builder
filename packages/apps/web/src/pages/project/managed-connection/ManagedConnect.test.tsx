import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import type { Change, Check, FoundDatabase, ManagedConnection } from '../../../lib/connections';
import { waitUntil } from '../../../test-wait';
import { ConnectDatabaseDialog } from '../ConnectDatabaseDialog';
import { POLL_MS } from './Provisioning';

const DB: FoundDatabase = {
  engine: 'postgresql',
  kind: 'aurora',
  identifier: 'game-pg',
  label: 'game-pg',
  version: '16.4',
  status: 'available',
  host: 'game-pg.cluster-x.ap-northeast-2.rds.amazonaws.com',
  port: 5432,
  database: 'games',
  security_groups: ['sg-db'],
  network: {
    vpc: 'vpc-1',
    vpc_cidrs: ['10.0.0.0/16'],
    subnets: [],
    endpoints: [],
    group_rules: {},
  },
  secrets: [
    {
      arn: 'arn:aws:secretsmanager:ap-northeast-2:1:secret:found',
      name: 'pg/app',
      origin: 'found',
    },
    {
      arn: 'arn:aws:secretsmanager:ap-northeast-2:1:secret:rds!cluster',
      name: 'rds!cluster-abc',
      origin: 'managed',
      kms_key_id: null,
    },
  ],
};

const RULE: Change = {
  kind: 'db_rule',
  target: 'sg-db',
  service: '',
  port: 5432,
  detail: { protocol: 'tcp', port: 5432, from_group: 'knoria-i1-conn-…' },
};
const ENDPOINT: Change = {
  kind: 'endpoint',
  target: 'vpc-1',
  service: 'secretsmanager',
  port: null,
  detail: { type: 'Interface', subnet: 'subnet-a', private_dns: true },
};
const READ: Change = {
  kind: 'secret_read',
  target: DB.secrets[1].arn,
  service: '',
  port: null,
  detail: {},
};

const CHECKS: Check[] = [
  { code: 'db_port', ok: false, reason: 'not_admitted', change: RULE },
  { code: 'reach.secretsmanager', ok: false, reason: 'no_endpoint', change: ENDPOINT },
  { code: 'reach.s3', ok: true, reason: 'endpoint', change: null },
  { code: 'reach.glue', ok: true, reason: 'endpoint', change: null },
  { code: 'secret', ok: false, reason: 'read_consent', change: READ },
];

const STEP_NAMES = [
  'security_group',
  'db_rule',
  'endpoints',
  'secret',
  'connector_role',
  'glue_connection',
  'catalog',
  'reader_role',
  'verify',
] as const;

function connection(
  status: ManagedConnection['status'],
  running: number,
  extra: Partial<ManagedConnection> = {},
): ManagedConnection {
  return {
    format_version: 1,
    id: 'c1',
    project_id: 'p1',
    created_by: 'u',
    status,
    engine: 'postgresql',
    db: {
      kind: 'aurora',
      identifier: 'game-pg',
      host: DB.host,
      port: 5432,
      database: 'games',
      vpc: 'vpc-1',
      security_groups: ['sg-db'],
    },
    secret_arn: '',
    secret_kms_key: '',
    subnet: 'subnet-a',
    availability_zone: 'ap-northeast-2a',
    consents: [],
    made: [],
    steps: STEP_NAMES.map((name, n) => ({
      name,
      status: n < running ? 'done' : n === running ? 'running' : 'pending',
      error: '',
    })),
    databases: [],
    catalog: '',
    reader_role_arn: '',
    workgroup: '',
    output_location: '',
    source_id: '',
    error: '',
    ...extra,
  };
}

const READY = connection('ready', 9, {
  databases: ['public', 'sales'],
  catalog: 'knoria_i1_c1abcdef',
  reader_role_arn: 'arn:aws:iam::111122223333:role/knoria-i1-conn-c1-reader',
  workgroup: 'knoria',
  output_location: 's3://knoria-bucket/results/p1/',
});

type Route = (body: unknown, method: string) => [number, unknown];

function serve(routes: Record<string, Route>) {
  const calls: { path: string; method: string; body: unknown; form: boolean }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = url.replace(/^\/api/, '');
      if (path.endsWith('/source-context/capabilities')) {
        return new Response(JSON.stringify({ enabled: false, can_review: false }), { status: 200 });
      }
      const method = init?.method ?? 'GET';
      // The start is a form (CloudFront encrypts its password field); the rest is JSON.
      const form =
        new Headers(init?.headers).get('content-type') === 'application/x-www-form-urlencoded';
      const sent = init?.body ? String(init.body) : undefined;
      const body =
        sent === undefined
          ? undefined
          : form
            ? Object.fromEntries(new URLSearchParams(sent))
            : JSON.parse(sent);
      calls.push({ path, method, body, form });
      const route = routes[`${method} ${path}`];
      if (!route) return new Response(JSON.stringify({ detail: 'no route' }), { status: 500 });
      const [status, payload] = route(body, method);
      return new Response(JSON.stringify(payload), { status });
    }),
  );
  return calls;
}

const DISCOVER = 'GET /projects/p1/connections/discover';
const LIST = 'GET /projects/p1/connections';
const PLAN = 'POST /projects/p1/connections/plan';
const START = 'POST /projects/p1/connections/start';
const ONE = 'GET /projects/p1/connections/c1';

async function openJdbc(user = userEvent.setup()) {
  const saved = vi.fn();
  const closed = vi.fn();
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ConnectDatabaseDialog
        projectId="p1"
        open
        onClose={closed}
        onSaved={saved}
        onChooseCsv={vi.fn()}
      />
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: /관계형 DB/ }));
  return { saved, closed, user };
}

/** Through the DB and its managed secret to the checklist. */
async function toChecklist(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: 'game-pg 연결' }));
  await user.click(screen.getByLabelText(/rds!cluster-abc/));
  await user.click(screen.getByRole('button', { name: '점검하기' }));
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test('lists the DBs Knoria found, and keeps the hand-made catalog path one click away', async () => {
  serve({ [DISCOVER]: () => [200, { databases: [DB] }], [LIST]: () => [200, []] });
  const { user } = await openJdbc();

  const card = (await screen.findByRole('button', { name: 'game-pg 연결' })).closest('li')!;
  expect(within(card).getByText('game-pg')).toBeInTheDocument();
  expect(within(card).getByText(/PostgreSQL · Aurora · 버전 16.4/)).toBeInTheDocument();
  expect(within(card).getByText('available')).toBeInTheDocument();
  // No input box on the first screen: a list to pick from.
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: '고급(직접 입력)' }));
  expect(screen.getByRole('button', { name: /현재 AWS 계정/ })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '이전' }));
  expect(await screen.findByRole('button', { name: 'game-pg 연결' })).toBeInTheDocument();
});

test('says nothing was found, and offers the hand-made path', async () => {
  serve({ [DISCOVER]: () => [200, { databases: [] }], [LIST]: () => [200, []] });
  await openJdbc();
  expect(await screen.findByText(/연결할 DB를 찾지 못했습니다/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '고급(직접 입력)' })).toBeInTheDocument();
});

test('an install that does not make connections shows only the hand-made path', async () => {
  serve({
    [DISCOVER]: () => [404, { detail: '이 설치에서는 Knoria가 연결을 만들지 않습니다.' }],
  });
  await openJdbc();
  expect(await screen.findByRole('button', { name: /현재 AWS 계정/ })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '고급(직접 입력)' })).not.toBeInTheDocument();
});

test('connects only once every change is agreed to, sending the changes as planned', async () => {
  const calls = serve({
    [DISCOVER]: () => [200, { databases: [DB] }],
    [LIST]: () => [200, []],
    [PLAN]: () => [
      200,
      {
        database: DB,
        subnet: 'subnet-a',
        availability_zone: 'ap-northeast-2a',
        checks: CHECKS,
        changes: [RULE, ENDPOINT, READ],
      },
    ],
    [START]: () => [202, connection('provisioning', 0)],
    [ONE]: () => [200, connection('provisioning', 0)],
  });
  const { user } = await openJdbc();
  await user.click(await screen.findByRole('button', { name: 'game-pg 연결' }));

  // The DB's own secret first, said as such; the database name as discovery found it.
  const accounts = screen.getAllByRole('radio');
  expect(accounts[0]).toHaveAccessibleName(/rds!cluster-abc/);
  expect(screen.getByText('DB가 관리하는 관리자 비밀')).toBeInTheDocument();
  expect(screen.getByLabelText('데이터베이스 이름')).toHaveValue('games');
  await user.click(accounts[0]);
  await user.click(screen.getByRole('button', { name: '점검하기' }));

  expect(await screen.findByText('DB 보안 그룹이 커넥터를 막고 있습니다.')).toBeInTheDocument();
  expect(
    screen.getByText(
      'sg-db에 인바운드 규칙 추가: TCP 5432, 출처는 커넥터 보안 그룹(knoria-i1-conn-…)',
    ),
  ).toBeInTheDocument();
  expect(
    screen.getByText('Secrets Manager에 닿지 않습니다. 엔드포인트를 만들겠습니다.'),
  ).toBeInTheDocument();
  expect(screen.getByText(/시간당 비용이 듭니다/)).toBeInTheDocument();
  expect(screen.getByText('Knoria가 이 비밀을 읽게 됩니다.')).toBeInTheDocument();
  expect(calls.find((c) => c.path.endsWith('/plan'))?.body).toEqual({
    kind: 'aurora',
    identifier: 'game-pg',
    database: 'games',
    secret_arn: DB.secrets[1].arn,
    new_secret: null,
    consents: [],
  });

  const connect = screen.getByRole('button', { name: '연결' });
  expect(connect).toBeDisabled();
  await user.click(screen.getByLabelText('규칙 추가에 동의'));
  await user.click(screen.getByLabelText('엔드포인트 생성에 동의'));
  expect(connect).toBeDisabled();
  await user.click(screen.getByLabelText('비밀 읽기에 동의'));
  expect(connect).toBeEnabled();
  await user.click(connect);

  expect(await screen.findByText('연결을 만드는 중')).toBeInTheDocument();
  const start = calls.find((c) => c.method === 'POST' && c.path.endsWith('/connections/start'));
  expect(start?.form).toBe(true);
  // A secret found: the form is the choice alone, no password field.
  expect(Object.keys(start?.body as object)).toEqual(['picked']);
  const picked = JSON.parse((start?.body as { picked: string }).picked);
  expect(picked).toMatchObject({ consents: [RULE, ENDPOINT, READ], new_secret: null });
});

test('follows the connection until it is ready, then saves the picked schemas as a source', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let reads = 0;
  const calls = serve({
    [DISCOVER]: () => [200, { databases: [DB] }],
    [LIST]: () => [200, []],
    [PLAN]: () => [
      200,
      {
        database: DB,
        subnet: 'subnet-a',
        availability_zone: 'ap-northeast-2a',
        checks: [{ code: 'secret', ok: false, reason: 'read_consent', change: READ }],
        changes: [READ],
      },
    ],
    [START]: () => [202, connection('provisioning', 0)],
    [ONE]: () => {
      reads += 1;
      return [200, reads === 1 ? connection('provisioning', 6) : READY];
    },
    'POST /projects/p1/sources': () => [201, { id: 'source-9' }],
  });
  const { user, saved } = await openJdbc(
    userEvent.setup({ advanceTimers: vi.advanceTimersByTime }),
  );
  await toChecklist(user);
  await user.click(await screen.findByLabelText('비밀 읽기에 동의'));
  await user.click(screen.getByRole('button', { name: '연결' }));

  // Said up front, so a few quiet minutes do not look stuck.
  expect(await screen.findByText(/보통 2~4분 걸리고/)).toBeInTheDocument();
  const catalog = screen.getByText('Athena 카탈로그와 커넥터 만들기').closest('li')!;
  expect(within(catalog).getByText('진행 중')).toBeInTheDocument();

  await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
  expect(await screen.findByText('연결됐습니다. 가져올 스키마를 고르세요')).toBeInTheDocument();
  expect(screen.getByLabelText('public')).toBeChecked();
  expect(screen.getByLabelText('sales')).toBeChecked();
  expect(screen.getByLabelText('소스 이름')).toHaveValue('game-pg');
  await user.click(screen.getByLabelText('sales'));
  await user.click(screen.getByRole('button', { name: '분석 시작' }));

  await waitUntil(() => expect(saved).toHaveBeenCalledWith('source-9'));
  expect(calls.find((c) => c.path === '/projects/p1/sources')?.body).toEqual({
    name: 'game-pg',
    managed_connection: 'c1',
    config: {
      account_mode: 'external',
      role_arn: READY.reader_role_arn,
      region: 'ap-northeast-2',
      table_bucket: '',
      catalog: 'knoria_i1_c1abcdef',
      connection: 'jdbc',
      databases: ['public'],
      workgroup: 'knoria',
      output_location: 's3://knoria-bucket/results/p1/',
    },
  });
});

test('a new DB user: the SQL to make one is shown, the password never is', async () => {
  const calls = serve({
    [DISCOVER]: () => [200, { databases: [{ ...DB, secrets: [] }] }],
    [LIST]: () => [200, []],
    [PLAN]: () => [
      200,
      {
        database: DB,
        subnet: 'subnet-a',
        availability_zone: 'ap-northeast-2a',
        checks: [{ code: 'secret', ok: true, reason: 'own', change: null }],
        changes: [],
      },
    ],
    [START]: () => [202, connection('provisioning', 0)],
    [ONE]: () => [200, connection('provisioning', 0)],
  });
  const { user } = await openJdbc();
  await user.click(await screen.findByRole('button', { name: 'game-pg 연결' }));

  // With no secret found, a new user is the choice already.
  expect(screen.getByRole('radio', { name: /새 DB 사용자로 만들기/ })).toBeChecked();
  await user.type(screen.getByLabelText('사용자 이름'), 'reader1');
  await user.type(screen.getByLabelText('비밀번호'), 's3cret-pw');
  const sql = screen.getByText(/CREATE USER reader1/);
  expect(sql).toHaveTextContent("CREATE USER reader1 WITH PASSWORD '<password>';");
  expect(sql).toHaveTextContent('GRANT SELECT ON ALL TABLES IN SCHEMA public TO reader1;');
  expect(screen.queryByText(/s3cret-pw/)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'SQL 복사' })).toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: '점검하기' }));
  expect(await screen.findByText('계정에서 바꿀 것이 없습니다.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '연결' })).toBeEnabled();
  const plan = calls.find((c) => c.path.endsWith('/plan'));
  expect(plan?.body).toMatchObject({ secret_arn: '', new_secret: { username: 'reader1' } });
  expect(JSON.stringify(plan?.body)).not.toContain('password'); // never the password, to plan

  // The password goes in the start form's own field alone (the field CloudFront encrypts),
  // as the screen encodes it: UTF-8, base64url, unpadded; never in the JSON of the choice.
  await user.click(screen.getByRole('button', { name: '연결' }));
  expect(await screen.findByText('연결을 만드는 중')).toBeInTheDocument();
  const start = calls.find((c) => c.method === 'POST' && c.path.endsWith('/connections/start'));
  expect(start?.form).toBe(true);
  const { picked, password } = start?.body as { picked: string; password: string };
  expect(password).toBe('czNjcmV0LXB3'); // s3cret-pw
  expect(JSON.parse(picked)).toMatchObject({ new_secret: { username: 'reader1' } });
  expect(picked).not.toContain('s3cret-pw');
  expect(picked).not.toContain('password');
});

test('a failed connection says why in plain words, and can be removed', async () => {
  const failed = connection('failed', 6, {
    error: 'catalog:catalog_timeout',
    steps: STEP_NAMES.map((name, n) => ({
      name,
      status: n < 6 ? 'undone' : n === 6 ? 'failed' : 'pending',
      error: n === 6 ? 'catalog_timeout' : '',
    })),
  });
  let removed = false;
  const calls = serve({
    [DISCOVER]: () => [200, { databases: [DB] }],
    [LIST]: () => [200, removed ? [] : [failed]],
    [ONE]: () => [200, failed],
    'DELETE /projects/p1/connections/c1': () => {
      removed = true;
      return [202, null];
    },
  });
  const { user } = await openJdbc();

  // A connection begun before (the window was closed) is taken up again from the list.
  await user.click(await screen.findByRole('button', { name: '이어서 보기' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Athena 카탈로그가 제때 만들어지지 않았습니다.',
  );
  expect(screen.getByText('그동안 만든 것은 모두 되돌렸습니다.')).toBeInTheDocument();
  // The raw code only under "details".
  expect(screen.getByText('catalog:catalog_timeout')).not.toBeVisible();

  await user.click(screen.getByRole('button', { name: '지우기' }));
  await waitUntil(() =>
    expect(calls.some((c) => c.method === 'DELETE' && c.path.endsWith('/connections/c1'))).toBe(
      true,
    ),
  );
  expect(await screen.findByRole('button', { name: 'game-pg 연결' })).toBeInTheDocument();
  await waitUntil(() => expect(screen.queryByText('이어서 보기')).not.toBeInTheDocument());
});
