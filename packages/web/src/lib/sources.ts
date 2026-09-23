import { request } from './api';

export type AthenaGlueAccess = { role_arn: string; region: string; external_id: string };

export type AthenaGlueConfig = AthenaGlueAccess & {
  databases: string[];
  workgroup: string;
  output_location: string;
};

export type Source = {
  id: string;
  project_id: string;
  kind: 'athena_glue';
  name: string;
  config: AthenaGlueConfig;
  created_at: string;
  updated_at: string;
  capture: { captured_at: string; table_count: number; catalog_key: string };
  last_error: string;
};

export type Column = { name: string; type: string; description: string };

export type Table = {
  database: string;
  name: string;
  description: string;
  table_type: string;
  location: string;
  columns: Column[];
  partition_keys: Column[];
};

export type Catalog = { captured_at: string; databases: string[]; tables: Table[] };

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/sources`;

export const sourcesApi = {
  list: (projectId: string) => request<{ sources: Source[] }>(base(projectId)),
  get: (projectId: string, sourceId: string) =>
    request<Source>(`${base(projectId)}/${encodeURIComponent(sourceId)}`),
  catalog: (projectId: string, sourceId: string) =>
    request<Catalog>(`${base(projectId)}/${encodeURIComponent(sourceId)}/catalog`),
  listDatabases: (projectId: string, access: AthenaGlueAccess) =>
    request<{ databases: string[] }>(`${base(projectId)}/athena-glue/databases`, {
      method: 'POST',
      body: JSON.stringify(access),
    }),
  create: (projectId: string, name: string, config: AthenaGlueConfig) =>
    request<Source>(base(projectId), { method: 'POST', body: JSON.stringify({ name, config }) }),
  recapture: (projectId: string, sourceId: string) =>
    request<Source>(`${base(projectId)}/${encodeURIComponent(sourceId)}/capture`, {
      method: 'POST',
    }),
};
