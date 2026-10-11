import { useQuery } from '@tanstack/react-query';
import { useRef } from 'react';
import { ApiError, request } from './api';
import type { components } from './api/schema.gen';
import { analysisStarted, documentsApi, type DocumentRecord } from './documents';
import { keys } from './query-keys';

type Schemas = components['schemas'];
export type ContextReview = Schemas['ContextReview'];
export type ContextDraft = Schemas['SourceContextDraftView'];
export type ContextBinding = Schemas['Binding'];
export type ContextCollection = Schemas['Collection'];
export type ContextTerm = Schemas['TermChoice'];
export type ContextMaterial = Schemas['MaterialInput'];
export type ContextChoice = Schemas['CollectionChoice'];
export type ContextReviewInput = Partial<Schemas['ReviewInput']> & { version: number };
export type BindingStatus = ContextBinding['status'];
export type BindingPage = Schemas['BindingPage'];
export type ContextStatus = Schemas['ContextStatus'];

const project = (id: string) => `/projects/${encodeURIComponent(id)}`;
const base = (projectId: string) => `${project(projectId)}/source-context`;
const one = (projectId: string, id: string) => `${base(projectId)}/${encodeURIComponent(id)}`;
const action = (projectId: string, id: string, name: string, version: number) =>
  request<ContextReview>(`${one(projectId, id)}/${name}`, {
    method: 'POST',
    body: JSON.stringify({ version }),
  });

export const contextApi = {
  capabilities: (projectId: string) =>
    request<Schemas['Capabilities']>(`${base(projectId)}/capabilities`),
  list: (projectId: string) => request<{ drafts: ContextDraft[] }>(base(projectId)),
  get: (projectId: string, id: string) => request<ContextReview>(one(projectId, id)),
  create: (projectId: string, requestId: string, materials: ContextMaterial[], sourceId = '') =>
    request<ContextReview>(base(projectId), {
      method: 'POST',
      body: JSON.stringify({ request_id: requestId, materials, source_id: sourceId }),
    }),
  reuse: (projectId: string, id: string, requestId: string) =>
    request<ContextReview>(`${one(projectId, id)}/reuse`, {
      method: 'POST',
      body: JSON.stringify({ request_id: requestId }),
    }),
  review: (projectId: string, id: string, body: ContextReviewInput) =>
    request<ContextReview>(one(projectId, id), { method: 'PATCH', body: JSON.stringify(body) }),
  bindings: (
    projectId: string,
    id: string,
    version: number,
    start = 0,
    status?: BindingStatus,
    query = '',
    accepted?: boolean,
  ) => {
    const params = new URLSearchParams({ version: String(version), start: String(start), query });
    if (status) params.set('status', status);
    if (accepted !== undefined) params.set('accepted', String(accepted));
    return request<BindingPage>(`${one(projectId, id)}/bindings?${params}`);
  },
  confirm: (p: string, id: string, version: number) => action(p, id, 'confirm', version),
  analyze: (p: string, id: string, version: number) => action(p, id, 'analyze', version),
  rebind: (p: string, id: string, version: number) => action(p, id, 'rebind', version),
  retry: (p: string, id: string, version: number) => action(p, id, 'retry', version),
  cancel: (p: string, id: string, version: number) => action(p, id, 'cancel', version),
  status: (p: string, sourceId: string) =>
    request<ContextStatus>(`${project(p)}/sources/${encodeURIComponent(sourceId)}/context`),
};

export function useContextCapabilities(projectId: string, enabled = true) {
  return useQuery({
    queryKey: keys.sourceContextOptions(projectId),
    queryFn: () => contextApi.capabilities(projectId),
    enabled,
    staleTime: 60_000,
    retry: false,
  });
}

/** A lost connection response reuses its intent; corrected settings get a fresh intent
 * over the same prepared files, without a second upload or a late capture overwriting it. */
export function useConnectionContext(projectId: string) {
  const attempts = useRef(new Map<string, string>());
  return async (draftId: string | undefined, settings: unknown): Promise<string | undefined> => {
    if (!draftId) return undefined;
    const key = JSON.stringify([projectId, draftId, settings]);
    let requestId = attempts.current.get(key);
    if (!requestId) {
      requestId = crypto.randomUUID();
      attempts.current.set(key, requestId);
    }
    return (await contextApi.reuse(projectId, draftId, requestId)).draft.id;
  };
}

export function contextWorking(view?: ContextReview) {
  return (
    !!view &&
    (['waiting_documents', 'preparing', 'waiting_catalog'].includes(view.draft.phase) ||
      (view.draft.phase === 'analyzing' && (!view.analysis || view.analysis.status === 'running')))
  );
}

export function collectionName(collection: ContextCollection) {
  return [collection.service || collection.group, collection.label || collection.name]
    .filter(Boolean)
    .join(' · ');
}

/** Phases in which the attached documents are still being made ready to read. */
export const PREPARING = ['waiting_documents', 'preparing'] as const;

/** Documents not ready yet, or one that stopped them: said per document, before any review. */
export function inPreparation({ draft }: ContextReview) {
  return (
    (PREPARING as readonly string[]).includes(draft.phase) ||
    (draft.phase === 'failed' && !draft.confirmed_revision)
  );
}

/** Where one attached document is, read from the document itself: the draft only says
 * that preparing failed, its documents say which one and why. */
export type MaterialState = 'waiting' | 'analyzing' | 'analyzed' | 'partial' | 'failed' | 'missing';

/** `null` is a document that is gone; `undefined` one not read yet. */
export function materialState(doc: DocumentRecord | null | undefined): MaterialState {
  if (doc === null) return 'missing';
  if (!doc || doc.status === 'uploaded') return 'waiting';
  if (doc.status === 'processing') return 'analyzing';
  if (doc.status === 'failed') return 'failed';
  // Analysed with pieces it could not read: preparing refuses it, as partial.
  return Object.keys(doc.failed_batches ?? {}).length ? 'partial' : 'analyzed';
}

/** A document that stops the preparation until it is analysed again or left out. */
export const blocks = (state: MaterialState) =>
  state === 'partial' || state === 'failed' || state === 'missing';

/** A document as read, or `null` when it is gone. */
export async function readMaterial(projectId: string, id: string) {
  try {
    return await documentsApi.get(projectId, id);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

/** Analyses again what stopped the preparation, then prepares again. A partial analysis is
 * analysed anew rather than reused; the documents already analysed are kept as they are. */
export async function retryPreparation(projectId: string, draftId: string) {
  const current = await contextApi.get(projectId, draftId);
  for (const material of current.draft.materials) {
    const document = await readMaterial(projectId, material.document_id);
    const state = materialState(document);
    if (document && (state === 'failed' || state === 'partial')) {
      await documentsApi.reanalyze(projectId, document.id);
      analysisStarted(document);
    }
  }
  return contextApi.retry(projectId, draftId, current.draft.version);
}

/** The same documents less `without`, prepared as a new draft (a draft's documents are
 * fixed); nothing is uploaded again. */
export async function prepareWithout(
  projectId: string,
  draftId: string,
  requestId: string,
  without: ReadonlySet<string>,
) {
  const current = await contextApi.get(projectId, draftId);
  const kept = current.draft.materials.filter((m) => !without.has(m.document_id));
  const next = await contextApi.create(projectId, requestId, kept, current.draft.source_id);
  // A failed draft holds none of its documents, so a cancel lost here only leaves it listed.
  await contextApi.cancel(projectId, draftId, current.draft.version).catch(() => undefined);
  return next;
}
