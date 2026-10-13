import { request, putFile } from './api';
import type { DocumentRecord } from './documents';

export type CollectionImport = {
  id: string;
  collection_id: string;
  version: number;
  phase: 'uploaded' | 'preparing' | 'ready' | 'analyzing' | 'review' | 'failed' | 'cancelled';
  total: number;
  completed: number;
  failed: number;
  unchanged: number;
  error: string;
  warnings: string[];
  change_ids: string[];
};
export type DocumentCollection = {
  id: string;
  name: string;
  active_import: string;
  pending_import: string;
  documents: number;
  import: CollectionImport;
};
export type BundleUnit = {
  path: string;
  document_id: string;
  title: string;
  change: 'new' | 'changed' | 'unchanged';
  metadata: Record<string, string | boolean>;
  document?: DocumentRecord;
};
export type BundleProposal = {
  id: string;
  name: string;
  kind: string;
  product: string;
  conflict: boolean;
  alternatives: {
    id: string;
    value: Record<string, unknown>;
    evidence: string[];
    sources?: {
      document_id: string;
      path: string;
      modified: string;
      api_version: string;
      source_url: string;
      synthetic?: boolean;
    }[];
  }[];
};
export type BundleTable = { path: string; columns: string[]; rows: number };
export type CollectionView = {
  collection: DocumentCollection;
  import: CollectionImport;
  items: BundleUnit[];
  total: number;
  missing?: { path: string; document_id: string }[];
  skipped_count?: number;
  warnings?: string[];
  products?: string[];
  directories?: { name: string; path: string; count: number }[];
  tables?: BundleTable[];
  counts?: Record<string, number>;
};
export const collectionKeys = {
  all: (p: string) => ['project', p, 'document-collections'] as const,
  imported: (p: string, id: string) => ['project', p, 'document-collections', id] as const,
};
const root = (p: string) => `/projects/${encodeURIComponent(p)}/document-collections`;
const imported = (p: string, id: string) => `${root(p)}/imports/${encodeURIComponent(id)}`;
const post = <T>(path: string, body: unknown) =>
  request<T>(path, { method: 'POST', body: JSON.stringify(body) });
export const collectionApi = {
  list: (p: string) => request<{ collections: DocumentCollection[] }>(root(p)),
  create: (p: string, name: string, collection_id = '') =>
    post<{ collection: DocumentCollection; import: CollectionImport; url: string }>(root(p), {
      name,
      collection_id,
    }),
  read: (p: string, id: string, options: Record<string, string | number | boolean> = {}) =>
    request<CollectionView>(
      `${imported(p, id)}?${new URLSearchParams(Object.entries(options).map(([k, v]) => [k, String(v)]))}`,
    ),
  prepare: (p: string, item: CollectionImport) =>
    post<CollectionImport>(`${imported(p, item.id)}/prepare`, { version: item.version }),
  analyze: (p: string, item: CollectionImport, removals: string[]) =>
    post<CollectionImport>(`${imported(p, item.id)}/analyze`, { version: item.version, removals }),
  cancel: (p: string, item: CollectionImport) =>
    post<CollectionImport>(`${imported(p, item.id)}/cancel`, { version: item.version }),
  propose: (p: string, item: CollectionImport, selections: Record<string, string>) =>
    post<{ change_ids: string[] }>(`${imported(p, item.id)}/proposals`, {
      version: item.version,
      selections,
    }),
  proposals: (p: string, id: string, offset: number) =>
    request<{ items: BundleProposal[]; total: number }>(
      `${imported(p, id)}?part=proposals&offset=${offset}`,
    ),
  summary: (p: string, id: string, offset = 0) =>
    request<{
      total: number;
      items: { document_id: string; title: string; summary: string }[];
      summary: {
        documents: number;
        products: Record<string, number>;
        proposals: number;
        conflicts: number;
        synthetic: number;
      };
    }>(`${imported(p, id)}?part=summary&offset=${offset}`),
  records: (p: string, id: string, path: string, offset: number, group_by = '') =>
    request<{ columns: string[]; rows: Record<string, string | number>[]; total: number }>(
      `${imported(p, id)}/records?${new URLSearchParams({ path, offset: String(offset), group_by })}`,
    ),
  file: (p: string, id: string, path: string) =>
    request<{ url: string }>(`${imported(p, id)}/file?${new URLSearchParams({ path })}`),
  search: (p: string, id: string, query: string, cursor = '') =>
    request<{
      matches: {
        document_id: string;
        name: string;
        title: string;
        evidence: { quote: string };
        source?: { path: string; synthetic: boolean };
      }[];
      next_cursor: string;
      incomplete: boolean;
      unavailable_documents: string[];
    }>(
      `/projects/${encodeURIComponent(p)}/documents/search/meaning?${new URLSearchParams({ collection_id: id, query, cursor })}`,
    ),
};

/** Browser folders become a bounded archive; the server validates every entry again. */
export async function folderArchive(
  files: File[],
  onRead: (done: number, total: number) => void,
): Promise<File> {
  if (files.length === 1 && files[0].name.toLowerCase().endsWith('.zip')) return files[0];
  if (files.length > 5000 || files.reduce((n, f) => n + f.size, 0) > 256 * 1024 ** 2)
    throw new Error('A folder may contain up to 5,000 files / 256 MiB.');
  const entries: Record<string, Uint8Array> = Object.create(null);
  for (let i = 0; i < files.length; i++) {
    const file = files[i];
    const path = (file.webkitRelativePath || file.name).normalize('NFC');
    if (path.split('/').some((part) => part.startsWith('.') || part === '__MACOSX')) continue;
    if (Object.hasOwn(entries, path)) throw new Error(`Duplicate path: ${path}`);
    entries[path] = new Uint8Array(await file.arrayBuffer());
    onRead(i + 1, files.length);
  }
  const bytes =
    typeof Worker === 'undefined'
      ? (await import('fflate')).zipSync(entries, { level: 1 })
      : await new Promise<Uint8Array>((resolve, reject) => {
          const worker = new Worker(new URL('./document-collection-worker.ts', import.meta.url), {
            type: 'module',
          });
          const timer = setTimeout(() => {
            worker.terminate();
            reject(new Error('Folder packing timed out.'));
          }, 60_000);
          const finish = () => {
            clearTimeout(timer);
            worker.terminate();
          };
          worker.onmessage = (event: MessageEvent<{ bytes?: Uint8Array; error?: string }>) => {
            finish();
            if (event.data.bytes) resolve(event.data.bytes);
            else reject(new Error(event.data.error || 'Folder packing failed.'));
          };
          worker.onerror = () => {
            finish();
            reject(new Error('Folder packing failed.'));
          };
          worker.postMessage(
            entries,
            Object.values(entries).map((data) => data.buffer as ArrayBuffer),
          );
        });
  if (bytes.length > 128 * 1024 ** 2) throw new Error('The archive exceeds 128 MiB.');
  return new File([new Uint8Array(bytes).buffer], 'documents.zip', { type: 'application/zip' });
}
export { putFile };
