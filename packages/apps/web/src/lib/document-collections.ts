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
  /** Why its analysis ended short of its documents (its model cost cap reached). */
  stopped?: string;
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
  document_type?: string;
  change: 'new' | 'changed' | 'unchanged';
  /** Free-form: its front matter, a listing's columns, a table's row grouping. */
  metadata: Record<string, string>;
  document?: DocumentRecord;
  queue_position?: number | null;
};
export type BundleProposal = {
  id: string;
  name: string;
  kind: string;
  conflict: boolean;
  spellings?: string[];
  alternatives: {
    id: string;
    value: Record<string, unknown>;
    evidence: string[];
    sources?: { document_id: string; path: string }[];
    state?: 'new' | 'applied' | 'pending' | 'rejected' | 'blocked' | 'choose';
    combinations?: {
      selection: Record<string, string>;
      state: 'pending' | 'rejected';
      change_id?: string;
    }[];
    blocked_reason?: string;
    evidence_count?: number;
    source_count?: number;
    original_families?: number;
    unclassified_sources?: number;
    requires?: {
      group_id: string;
      name: string;
      alternatives: { id: string; value: Record<string, unknown>; state?: string }[];
    }[];
  }[];
};
export function proposalState(
  option: BundleProposal['alternatives'][number],
  selected: Record<string, string>,
  chosen = false,
) {
  const state = option.state ?? 'new';
  if (state === 'blocked' || state === 'applied') return state;
  const required = option.requires ?? [];
  if (chosen && required.some((dependency) => !selected[dependency.group_id])) return 'choose';
  if (!required.some((dependency) => dependency.alternatives.length > 1)) return state;
  if (required.some((dependency) => !selected[dependency.group_id])) return 'choose';
  const known = option.combinations?.find(
    (combination) =>
      Object.keys(combination.selection).length === required.length &&
      required.every(
        (dependency) =>
          combination.selection[dependency.group_id] === selected[dependency.group_id],
      ),
  );
  return known?.state ?? 'new';
}
export type ProposalPage = {
  review_registry?: boolean;
  items: BundleProposal[];
  total: number;
  import?: CollectionImport;
  review_token?: string;
  knowledge_version?: number;
  counts?: Record<string, number>;
};
export type BundleTable = {
  path: string;
  columns: string[];
  rows: number;
  grouping?: Record<string, string>;
};
export type SkippedFile = { path: string; reason: string };
export type CollectionView = {
  collection: DocumentCollection;
  import: CollectionImport;
  items: BundleUnit[];
  total: number;
  missing?: { path: string; document_id: string }[];
  skipped_count?: number;
  skipped?: SkippedFile[];
  warnings?: string[];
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
  list: (p: string, signal?: AbortSignal) =>
    request<{ collections: DocumentCollection[] }>(root(p), { signal }),
  create: (p: string, name: string, files: PickedFile[], collection_id = '') =>
    post<{
      collection: DocumentCollection;
      import: CollectionImport;
      uploads: number;
      skipped: SkippedFile[];
    }>(root(p), {
      name,
      collection_id,
      files: files.map(({ path, size }) => ({ path, size })),
    }),
  uploads: (p: string, id: string, offset: number) =>
    post<{ total: number; links: { path: string; size: number; url: string }[] }>(
      `${imported(p, id)}/uploads`,
      { offset },
    ),
  read: (
    p: string,
    id: string,
    options: Record<string, string | number | boolean> = {},
    signal?: AbortSignal,
  ) =>
    request<CollectionView>(
      `${imported(p, id)}?${new URLSearchParams(Object.entries(options).map(([k, v]) => [k, String(v)]))}`,
      { signal },
    ),
  prepare: (p: string, item: CollectionImport) =>
    post<CollectionImport>(`${imported(p, item.id)}/prepare`, { version: item.version }),
  analyze: (p: string, item: CollectionImport, removals: string[]) =>
    post<CollectionImport>(`${imported(p, item.id)}/analyze`, { version: item.version, removals }),
  cancel: (p: string, item: CollectionImport) =>
    post<CollectionImport>(`${imported(p, item.id)}/cancel`, { version: item.version }),
  propose: (
    p: string,
    item: CollectionImport,
    selections: Record<string, string>,
    review_token?: string,
  ) =>
    post<{ change_ids: string[] }>(`${imported(p, item.id)}/proposals`, {
      version: item.version,
      selections,
      ...(review_token ? { review_token } : {}),
    }),
  proposals: (p: string, id: string, offset: number, includeResolved = false) =>
    request<ProposalPage>(
      `${imported(p, id)}?part=proposals&review=decisions&offset=${offset}&include_resolved=${includeResolved}`,
    ),
  proposalSources: (
    p: string,
    id: string,
    group: string,
    alternative: string,
    token: string,
    offset = 0,
  ) =>
    request<{
      items: {
        document_id: string;
        path: string;
        family: number | null;
        analysis_version: number;
      }[];
      total: number;
      next: number | null;
    }>(
      `${imported(p, id)}/proposal-sources?${new URLSearchParams({
        group_id: group,
        alternative_id: alternative,
        review_token: token,
        offset: String(offset),
      })}`,
    ),
  summary: (p: string, id: string, offset = 0) =>
    request<{
      total: number;
      items: { document_id: string; title: string; summary: string }[];
      summary: {
        documents: number;
        types: Record<string, number>;
        proposals: number;
        conflicts: number;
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
        source?: { path: string };
      }[];
      next_cursor: string;
      incomplete: boolean;
      unavailable_documents: string[];
    }>(
      `/projects/${encodeURIComponent(p)}/documents/search/meaning?${new URLSearchParams({ collection_id: id, query, cursor })}`,
    ),
};

/** What one file may be: each is uploaded on its own, its length signed into its link. */
export const MAX_FILE_BYTES = 500 * 1024 ** 2;
export const MAX_FILES = 5000;
/** Opened by nobody: a person unpacks one and uploads the folder. */
const ARCHIVES = /\.(zip|7z|rar|tar|gz|tgz|bz2|xz|zst|jar)$/i;

/** A file of the picked folder: its path as the picker gives it (the folder's own name
 * first), its path in the folder (as the server names it), its size. */
export type PickedFile = { path: string; inFolder: string; size: number; file: File };

/** A picked folder's files, hidden ones left out, and those the server will not take
 * (archives, files over MAX_FILE_BYTES), each with why, to say before anything is sent.
 * The server lists and decides again. */
export function pickFolder(files: File[]): { picked: PickedFile[]; skipped: SkippedFile[] } {
  const all = files.map((file) => ({
    path: (file.webkitRelativePath || file.name).normalize('NFC'),
    size: file.size,
    file,
  }));
  const roots = new Set(all.map((f) => f.path.split('/')[0]));
  const shared = roots.size === 1 && all.every((f) => f.path.includes('/'));
  const picked: PickedFile[] = [],
    skipped: SkippedFile[] = [];
  for (const f of all) {
    const inFolder = shared ? f.path.slice(f.path.indexOf('/') + 1) : f.path;
    if (inFolder.split('/').some((part) => part.startsWith('.') || part === '__MACOSX')) continue;
    picked.push({ ...f, inFolder });
    if (ARCHIVES.test(inFolder)) skipped.push({ path: inFolder, reason: 'archive' });
    else if (f.size > MAX_FILE_BYTES) skipped.push({ path: inFolder, reason: 'too_large' });
  }
  return { picked, skipped };
}

/** Uploads each file the server listed to its own link, a few at once; `onProgress`
 * gets the files done, how many there are, and the share of `files`' bytes sent. */
export async function uploadFiles(
  projectId: string,
  importId: string,
  files: PickedFile[],
  onProgress: (done: number, total: number, fraction: number) => void,
): Promise<void> {
  const byPath = new Map(files.map((f) => [f.inFolder, f]));
  const total = Math.max(
    1,
    files.reduce((n, f) => n + f.size, 0),
  );
  const sent = new Map<string, number>();
  let done = 0,
    count = 0,
    offset = 0;
  const report = () =>
    onProgress(done, count, Math.min(1, [...sent.values()].reduce((n, v) => n + v, 0) / total));
  for (;;) {
    const page = await collectionApi.uploads(projectId, importId, offset);
    count = page.total;
    const queue = [...page.links];
    await Promise.all(
      Array.from({ length: Math.min(4, queue.length) }, async () => {
        for (let link = queue.shift(); link; link = queue.shift()) {
          const file = byPath.get(link.path);
          if (!file) throw new Error(`Missing file: ${link.path}`);
          const path = link.path;
          await putFile(
            link.url,
            file.file,
            (fraction) => {
              sent.set(path, fraction * file.size);
              report();
            },
            'application/octet-stream',
          );
          sent.set(path, file.size);
          done += 1;
          report();
        }
      }),
    );
    offset += page.links.length;
    if (!page.links.length || offset >= page.total) return;
  }
}
export { putFile };
