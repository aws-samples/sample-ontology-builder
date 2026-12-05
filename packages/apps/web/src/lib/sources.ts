import i18n from '../i18n';
import { putFile, request } from './api';
import type { components } from './api/schema.gen';
import { observeChanges, type ChangeObserver, type Topic } from './realtime';

export type AthenaGlueAccess = {
  account_mode?: 'external' | 'current';
  role_arn: string;
  region: string;
  /** An S3 table bucket; empty: the account's Glue Data Catalog. */
  table_bucket: string;
  /** A catalog made in Athena (a JDBC data source, a connector); empty: the Glue catalog. */
  catalog: string;
};

export type AthenaGlueConfig = AthenaGlueAccess & {
  connection?: Exclude<Connection, 'csv' | 'file' | 'copy'> | null;
  databases: string[];
  workgroup: string;
  output_location: string;
};

export type ColumnType =
  'string' | 'bigint' | 'decimal' | 'double' | 'boolean' | 'date' | 'timestamp';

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
  json_input?: {
    table_key: string;
    revision: string;
    manifest_key: string;
    prepared_prefix: string;
  } | null;
};

export type CsvConfig = { glue_database: string; tables: CsvTable[] };
export type FileConfig = CsvConfig & { format_version: 1; revision: number; import_id: string };

/** A customer's warehouse copied once into our account: its Glue database of our own. */
export type WarehouseCopyConfig = { import_id: string; glue_database: string };

type SourceBase = {
  id: string;
  project_id: string;
  name: string;
  status: 'ready' | 'importing' | 'failed';
  created_at: string;
  updated_at: string;
  capture: { captured_at: string; table_count: number; catalog_key: string } | null;
  last_error: string;
  /** Who connected it (their username); empty when an operator made it. */
  created_by: string;
  /** What one analysis of it may scan; null: the deployment's default. */
  analysis_budget_bytes: number | null;
  settings_changed_by: string;
  settings_changed_at: string | null;
};

/** A source's analysis budget as it stands: set, or the default; and what it may be set to. */
export type AnalysisBudget = {
  bytes: number;
  is_default: boolean;
  default_bytes: number;
  min_bytes: number;
  max_bytes: number;
};

export type Source =
  | (SourceBase & { kind: 'athena_glue'; config: AthenaGlueConfig })
  | (SourceBase & { kind: 'csv_upload'; config: CsvConfig })
  | (SourceBase & { kind: 'file_upload'; config: FileConfig })
  | (SourceBase & { kind: 'warehouse_copy'; config: WarehouseCopyConfig });

/** A source as the API reads it out (one, or the list): with its analysis budget. */
export type SourceView = Source & { analysis_budget: AnalysisBudget };

/** A source's settings to change; a field left out stays as it is. */
export type SourceSettings = {
  /** null: the deployment's default again. */
  analysis_budget_bytes?: number | null;
};

/** How a source is connected: the way chosen in the connect dialog, or a copy made for it. */
export type Connection = 'glue' | 's3tables' | 'jdbc' | 'connector' | 'csv' | 'file' | 'copy';

let fileUploads = false;
export function setFileUploads(enabled: boolean) {
  fileUploads = enabled;
}
export function fileUploadsEnabled() {
  return fileUploads;
}

/** Progress counts input files even when a JSON file becomes several tables. */
export function importFiles(source?: Source): CsvTable[] | undefined {
  if (source?.kind === 'csv_upload') return source.config.tables;
  if (source?.kind !== 'file_upload') return undefined;
  return [...new Set(source.config.tables.map((table) => table.upload_id))].map((uploadId) => {
    const tables = source.config.tables.filter((table) => table.upload_id === uploadId);
    return {
      ...tables[0],
      table_name: uploadId,
      status: tables.some((table) => table.status === 'importing')
        ? 'importing'
        : tables.some((table) => table.status === 'failed')
          ? 'failed'
          : 'ready',
    };
  });
}

export function connectionOf(source: Source): Connection {
  if (source.kind === 'csv_upload') return 'csv';
  if (source.kind === 'file_upload') return 'file';
  if (source.kind === 'warehouse_copy') return 'copy';
  const { connection, table_bucket, catalog } = source.config;
  return connection ?? (table_bucket ? 's3tables' : catalog ? 'jdbc' : 'glue');
}

function catalogLabel(config: AthenaGlueConfig): string {
  if (config.table_bucket) return `S3 Tables ${config.table_bucket} · `;
  if (config.catalog) return `${i18n.t('sources:summary.catalog', { name: config.catalog })} · `;
  return '';
}

/** What a source reads from, in one line. */
export function sourceSummary(source: Source): string {
  const tables = i18n.t('sources:summary.tables', { count: source.capture?.table_count ?? 0 });
  switch (source.kind) {
    case 'csv_upload':
      return `${i18n.t('sources:summary.csvFiles', { count: source.config.tables.length })} · ${tables}`;
    case 'file_upload':
      return `${i18n.t('sources:summary.uploadFiles', { count: new Set(source.config.tables.map((t) => t.upload_id)).size })} · ${tables}`;
    case 'warehouse_copy':
      return `${source.config.glue_database} · ${tables}`;
    case 'athena_glue':
      return `${catalogLabel(source.config)}${source.config.databases.join(' · ')} · ${tables}`;
    default:
      // A kind this screen does not know yet (drift.ts fails the build on one): what every
      // source has, not a config read as another kind's.
      return tables;
  }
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

export type TableSample = {
  sql: string;
  columns: string[];
  rows: (string | null)[][];
  types: string[];
  truncated: boolean;
  scanned_bytes: number;
  billing_known: boolean;
  elapsed_ms: number;
};

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/sources`;

export const sourcesApi = {
  list: (projectId: string, signal?: AbortSignal) =>
    request<{ sources: SourceView[] }>(base(projectId), { signal }),
  get: (projectId: string, sourceId: string) =>
    request<SourceView>(`${base(projectId)}/${encodeURIComponent(sourceId)}`),
  /** Owners only: out of the knowledge (a version of its own), then what Knoria made of it. */
  remove: (projectId: string, sourceId: string) =>
    request<void>(`${base(projectId)}/${encodeURIComponent(sourceId)}`, { method: 'DELETE' }),
  /** Owners only. */
  changeSettings: (projectId: string, sourceId: string, settings: SourceSettings) =>
    request<SourceView>(`${base(projectId)}/${encodeURIComponent(sourceId)}/settings`, {
      method: 'PATCH',
      body: JSON.stringify(settings),
    }),
  catalog: (projectId: string, sourceId: string) =>
    request<Catalog>(`${base(projectId)}/${encodeURIComponent(sourceId)}/catalog`),
  sample: (
    projectId: string,
    sourceId: string,
    body: { database: string; table: string; sql: string },
  ) =>
    request<TableSample>(`${base(projectId)}/${encodeURIComponent(sourceId)}/sample`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  trust: (projectId: string) =>
    request<{ external_id: string; worker_role_arn: string | null }>(
      `${base(projectId)}/athena-glue/trust`,
    ),
  listDatabases: (projectId: string, access: AthenaGlueAccess) =>
    request<{
      databases: string[];
      workgroup?: string;
      output_location?: string;
      analysis_budget?: AnalysisBudget;
      can_manage_budget?: boolean;
    }>(`${base(projectId)}/athena-glue/databases`, {
      method: 'POST',
      body: JSON.stringify(access),
    }),
  create: (
    projectId: string,
    name: string,
    config: AthenaGlueConfig,
    analysisBudgetBytes?: number | null,
    contextDraftId?: string,
    /** A ready connection Knoria made (connections.ts): the server reads how it is
     * reached from its record, and keeps of `config` the databases picked. */
    managedConnection?: string,
  ) =>
    request<SourceView>(base(projectId), {
      method: 'POST',
      body: JSON.stringify({
        name,
        config,
        analysis_budget_bytes: analysisBudgetBytes,
        context_draft_id: contextDraftId,
        managed_connection: managedConnection,
      }),
    }),
  recapture: (projectId: string, sourceId: string) =>
    request<SourceView>(`${base(projectId)}/${encodeURIComponent(sourceId)}/capture`, {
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

/** What a re-import does with one table: imported again (with the columns it changes and
 * the type each becomes), left as it is, or refused with the reason. */
export type ReimportTable = components['schemas']['ReimportTable'];
export type CsvReimport = Omit<components['schemas']['ReimportOut'], 'source'> & {
  source: Source;
};

const project = (projectId: string) => `/projects/${encodeURIComponent(projectId)}`;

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
    await putFile(ticket.url, file, onProgress);
    return request<CsvPreview>(
      `${project(projectId)}/csv-uploads/${encodeURIComponent(ticket.upload_id)}/preview`,
      { method: 'POST' },
    );
  },
  createSource: (
    projectId: string,
    name: string,
    tables: CsvTableInput[],
    contextDraftId?: string,
  ) =>
    request<Source>(`${project(projectId)}/csv-sources`, {
      method: 'POST',
      body: JSON.stringify({ name, tables, context_draft_id: contextDraftId }),
    }),
  addTables: (projectId: string, sourceId: string, tables: CsvTableInput[]) =>
    request<Source>(`${project(projectId)}/sources/${encodeURIComponent(sourceId)}/csv-tables`, {
      method: 'POST',
      body: JSON.stringify({ tables }),
    }),
  /** Import again the files whose import failed, as they were uploaded and typed. */
  retryTables: (projectId: string, sourceId: string) =>
    request<Source>(
      `${project(projectId)}/sources/${encodeURIComponent(sourceId)}/csv-tables/retry`,
      { method: 'POST' },
    ),
  /** Import the tables again with today's types, under the same names (each file uploaded
   * again and previewed, by table name; a table left out is read from its kept upload). */
  reimportTables: (projectId: string, sourceId: string, uploads: Record<string, string>) =>
    request<CsvReimport>(
      `${project(projectId)}/sources/${encodeURIComponent(sourceId)}/csv-tables/reimport`,
      { method: 'POST', body: JSON.stringify({ uploads }) },
    ),
  deleteTable: (projectId: string, sourceId: string, table: string) =>
    request<Source>(
      `${project(projectId)}/sources/${encodeURIComponent(sourceId)}/csv-tables/${encodeURIComponent(table)}`,
      { method: 'DELETE' },
    ),
};

export type JsonSelection = { table_key: string; revision: string };
export type FileTablePreview = {
  spec: CsvTableSpec;
  rows: (string | null)[][];
  row_count: number | null;
  parent_key: string | null;
  json_input: JsonSelection | null;
};
export type FilePreview = {
  upload_id: string;
  file_name: string;
  status: 'queued' | 'preparing' | 'ready' | 'failed';
  format: 'csv' | 'json';
  size: number;
  tables: FileTablePreview[];
  encoding: string;
  delimiter: string;
  error: string;
};
export type FileTableInput = CsvTableInput & { json_input?: JsonSelection | null };

/** How often a JSON file being prepared is read again when no change is notified. */
const PREVIEW_EVERY_MS = 1000;

export const fileApi = {
  async upload(
    projectId: string,
    file: File,
    onProgress: (fraction: number) => void,
    onStage: (stage: FilePreview['status']) => void,
    signal: AbortSignal,
    origin?: { relative_path: string },
    /** The upload's record changes (useChangeObserver); without it, a read every second. */
    observe: (project: string, topic: Topic) => ChangeObserver = (project, topic) =>
      observeChanges(null, project, topic),
  ): Promise<FilePreview> {
    const {
      uploads: [ticket],
    } = await request<{
      uploads: { upload_id: string; url: string }[];
    }>(`${project(projectId)}/file-uploads`, {
      method: 'POST',
      body: JSON.stringify({ files: [origin ? { name: file.name, ...origin } : file.name] }),
      signal,
    });
    await putFile(ticket.url, file, onProgress, undefined, signal);
    const path = `${project(projectId)}/file-uploads/${encodeURIComponent(ticket.upload_id)}/preview`;
    // Watched before preparing starts: a change while it is asked for is not missed.
    const changes = observe(projectId, { kind: 'upload', resource_id: ticket.upload_id });
    try {
      let preview = await request<FilePreview>(path, { method: 'POST', signal });
      while (preview.status === 'queued' || preview.status === 'preparing') {
        onStage(preview.status);
        await changes.wait(PREVIEW_EVERY_MS, signal);
        preview = await request<FilePreview>(path, { signal });
      }
      if (preview.status === 'failed') throw new Error(preview.error);
      return preview;
    } finally {
      changes.stop();
    }
  },
  createSource: (
    projectId: string,
    name: string,
    tables: FileTableInput[],
    contextDraftId?: string,
  ) =>
    request<Source>(`${project(projectId)}/file-sources`, {
      method: 'POST',
      body: JSON.stringify({ name, tables, context_draft_id: contextDraftId }),
    }),
  addTables: (projectId: string, sourceId: string, tables: FileTableInput[]) =>
    request<Source>(`${base(projectId)}/${encodeURIComponent(sourceId)}/file-tables`, {
      method: 'POST',
      body: JSON.stringify({ tables }),
    }),
  retry: (projectId: string, sourceId: string) =>
    request<Source>(`${base(projectId)}/${encodeURIComponent(sourceId)}/file-tables/retry`, {
      method: 'POST',
    }),
  deleteFile: (projectId: string, sourceId: string, uploadId: string) =>
    request<Source>(
      `${base(projectId)}/${encodeURIComponent(sourceId)}/files/${encodeURIComponent(uploadId)}`,
      { method: 'DELETE' },
    ),
};
