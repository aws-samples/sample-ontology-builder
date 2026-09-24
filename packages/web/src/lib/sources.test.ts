import { connectionOf, type Source } from './sources';

const base = {
  id: 's1',
  project_id: 'p1',
  name: 'DW',
  status: 'ready' as const,
  created_at: '',
  updated_at: '',
  capture: null,
  last_error: '',
};
const glue = (config: Partial<Extract<Source, { kind: 'athena_glue' }>['config']>): Source => ({
  ...base,
  kind: 'athena_glue',
  config: {
    role_arn: '',
    region: 'ap-northeast-2',
    external_id: '',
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
