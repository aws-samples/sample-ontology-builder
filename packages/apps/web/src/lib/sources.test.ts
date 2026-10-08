import { connectionOf, sourceSummary, type Source } from './sources';

const base = {
  id: 's1',
  project_id: 'p1',
  name: 'DW',
  status: 'ready' as const,
  created_at: '',
  updated_at: '',
  capture: null,
  last_error: '',
  created_by: '',
  analysis_budget_bytes: null,
  settings_changed_by: '',
  settings_changed_at: null,
};
const glue = (config: Partial<Extract<Source, { kind: 'athena_glue' }>['config']>): Source => ({
  ...base,
  kind: 'athena_glue',
  config: {
    role_arn: '',
    region: 'ap-northeast-2',
    table_bucket: '',
    catalog: '',
    databases: ['dw'],
    workgroup: 'primary',
    output_location: 's3://r/',
    ...config,
  },
});

test('a source shows the way it was connected', () => {
  expect(connectionOf(glue({}))).toBe('glue');
  expect(connectionOf(glue({ table_bucket: 'lake' }))).toBe('s3tables');
  // A JDBC database and a connector are both a catalog made in Athena: the choice tells.
  expect(connectionOf(glue({ catalog: 'pg', connection: 'jdbc' }))).toBe('jdbc');
  expect(connectionOf(glue({ catalog: 'dbx', connection: 'connector' }))).toBe('connector');
  expect(
    connectionOf({ ...base, kind: 'csv_upload', config: { glue_database: 'u', tables: [] } }),
  ).toBe('csv');
});

const copy = (): Source => ({
  ...base,
  kind: 'warehouse_copy',
  config: { import_id: 'i1', glue_database: 'kcopy_demo' },
  capture: { captured_at: '', table_count: 3, catalog_key: '' },
});

test('a copied warehouse is a copy, said by its database', () => {
  expect(connectionOf(copy())).toBe('copy');
  expect(sourceSummary(copy())).toBe('kcopy_demo · 테이블 3개');
});

test('a kind the screen does not know yet is said by its tables, not read as another kind', () => {
  const unknown = { ...copy(), kind: 'lakehouse', config: {} } as unknown as Source;
  expect(sourceSummary(unknown)).toBe('테이블 3개');
});
