import { request } from './api';

export type AthenaGlueAccess = { role_arn: string; region: string; external_id: string };

export type AthenaGlueConfig = AthenaGlueAccess & {
  databases: string[];
  workgroup: string;
  output_location: string;
};

export type ColumnType = 'string' | 'bigint' | 'double' | 'boolean' | 'date' | 'timestamp';

export type CsvColumn = { name: string; type: ColumnType; source_name: string };

export type CsvTableSpec = { table_name: string; columns: CsvColumn[] };

export type CsvTable = {
  table_name: string;
  upload_id: string;
  file_name: string;
  spec: CsvTableSpec;
  encoding: string;
  delimiter: string;
  status: 'importing' | 'ready' | 'failed';
  lossy_rows: Record<string, number>;
  error: string;
  imported_at: string | null;
};

export type CsvConfig = { glue_database: string; tables: CsvTable[] };

type SourceBase = {
  id: string;
  project_id: string;
  name: string;
  status: 'ready' | 'importing' | 'failed';
  created_at: string;
  updated_at: string;
  capture: { captured_at: string; table_count: number; catalog_key: string } | null;
  last_error: string;
};

export type Source =
  | (SourceBase & { kind: 'athena_glue'; config: AthenaGlueConfig })
  | (SourceBase & { kind: 'csv_upload'; config: CsvConfig });

/** What a source reads from, in one line. */
export function sourceSummary(source: Source): string {
  const tables = `테이블 ${source.capture?.table_count ?? 0}개`;
  return source.kind === 'csv_upload'
    ? `CSV 파일 ${source.config.tables.length}개 · ${tables}`
    : `${source.config.databases.join(' · ')} · ${tables}`;
}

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

export type CsvPreview = {
  upload_id: string;
  file_name: string;
  size: number;
  encoding: string;
  delimiter: string;
  spec: CsvTableSpec;
  rows: string[][];
};

export type CsvTableInput = { upload_id: string; spec: CsvTableSpec };

const project = (projectId: string) => `/projects/${encodeURIComponent(projectId)}`;

/** PUT with progress; fetch cannot report upload progress. */
function put(url: string, file: File, onProgress: (fraction: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', url);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new Error(`업로드 실패 (${xhr.status})`));
    xhr.onerror = () => reject(new Error('업로드 중 연결이 끊겼습니다.'));
    xhr.send(file);
  });
}

export const csvApi = {
  async upload(
    projectId: string,
    file: File,
    onProgress: (fraction: number) => void,
  ): Promise<CsvPreview> {
    const {
      uploads: [ticket],
    } = await request<{ uploads: { upload_id: string; url: string }[] }>(
      `${project(projectId)}/csv-uploads`,
      { method: 'POST', body: JSON.stringify({ files: [file.name] }) },
    );
    await put(ticket.url, file, onProgress);
    return request<CsvPreview>(
      `${project(projectId)}/csv-uploads/${encodeURIComponent(ticket.upload_id)}/preview`,
      { method: 'POST' },
    );
  },
  createSource: (projectId: string, name: string, tables: CsvTableInput[]) =>
    request<Source>(`${project(projectId)}/csv-sources`, {
      method: 'POST',
      body: JSON.stringify({ name, tables }),
    }),
  addTables: (projectId: string, sourceId: string, tables: CsvTableInput[]) =>
    request<Source>(`${project(projectId)}/sources/${encodeURIComponent(sourceId)}/csv-tables`, {
      method: 'POST',
      body: JSON.stringify({ tables }),
    }),
  deleteTable: (projectId: string, sourceId: string, table: string) =>
    request<Source>(
      `${project(projectId)}/sources/${encodeURIComponent(sourceId)}/csv-tables/${encodeURIComponent(table)}`,
      { method: 'DELETE' },
    ),
};
