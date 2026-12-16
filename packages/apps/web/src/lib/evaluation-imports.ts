import { locale } from '../i18n';
import { authorization, request } from './api';
import { invocationsOf, invokeRuntime, runtimeSession } from './agentcore';
import type { components } from './api/schema.gen';
import type { ReferenceInput } from './evaluations';

type Schemas = components['schemas'];
export type RegistrationSession = Schemas['ImportView'];
export type RegistrationDraft = Schemas['DraftView'];
export type RegistrationEvent = {
  type: 'started' | 'text' | 'progress' | 'working' | 'done' | 'error';
  text?: string;
  message?: string;
  status?: number;
};
export type RegistrationBrief = {
  id: string;
  status: string;
  created_at: string;
  total: number;
  files: string[];
};
export const importKeys = {
  all: (p: string) => ['project', p, 'evaluation-imports'] as const,
  session: (p: string, id: string | null) => ['project', p, 'evaluation-imports', id] as const,
};
const root = (p: string) => `/projects/${encodeURIComponent(p)}/evaluations/imports`;
let invocations = invocationsOf('evaluator', undefined);
export function setEvaluatorRuntime(arn?: string) {
  invocations = invocationsOf('evaluator', arn);
}
export const registrationApi = {
  list: (p: string) => request<{ sessions: RegistrationBrief[] }>(root(p)),
  create: (p: string) => request<RegistrationSession>(root(p), { method: 'POST' }),
  get: (p: string, id: string, offset = 0) =>
    request<RegistrationSession>(`${root(p)}/${encodeURIComponent(id)}?offset=${offset}`),
  file: (p: string, id: string, file: string) =>
    request<{ url: string }>(
      `${root(p)}/${encodeURIComponent(id)}/files/${encodeURIComponent(file)}/view`,
    ),
  upload: async (p: string, session: RegistrationSession, file: File) => {
    const upload = await request<Schemas['ImportUpload']>(
      `${root(p)}/${encodeURIComponent(session.id)}/files`,
      {
        method: 'POST',
        body: JSON.stringify({ revision: session.revision, name: file.name, size: file.size }),
      },
    );
    const response = await fetch(upload.url, {
      method: 'PUT',
      headers: {
        'content-type': upload.media_type,
        ...(upload.url.startsWith('/api/') ? authorization() : {}),
      },
      body: file,
    });
    if (!response.ok) throw new Error(`${file.name}: ${response.status}`);
    return request<RegistrationSession>(
      `${root(p)}/${encodeURIComponent(session.id)}/files/${upload.file.id}/complete`,
      {
        method: 'POST',
        body: JSON.stringify({ revision: upload.revision }),
      },
    );
  },
  edit: (
    p: string,
    session: RegistrationSession,
    draft: RegistrationDraft,
    reference: ReferenceInput,
    confirmed: boolean,
  ) =>
    request<Schemas['DraftEditView']>(`${root(p)}/${session.id}/drafts/${draft.id}`, {
      method: 'PUT',
      body: JSON.stringify({
        revision: session.revision,
        draft_revision: draft.revision,
        reference,
        sql_confirmed: confirmed,
      }),
    }),
  register: (p: string, session: RegistrationSession, drafts: Record<string, number>) =>
    request<RegistrationSession>(`${root(p)}/${session.id}/register`, {
      method: 'POST',
      body: JSON.stringify({ revision: session.revision, drafts, reviewed: true }),
    }),
  cancel: (p: string, session: RegistrationSession) =>
    request<RegistrationSession>(`${root(p)}/${session.id}/cancel`, {
      method: 'POST',
      body: JSON.stringify({ task_id: session.task_id }),
    }),
  talk: (
    p: string,
    session: RegistrationSession,
    message: string,
    onEvent: (event: RegistrationEvent) => void,
    unreachable: string,
    filesOnly = false,
  ) =>
    invokeRuntime<RegistrationEvent>(
      invocations,
      runtimeSession('evaluator', p),
      {
        project_id: p,
        session_id: session.id,
        revision: session.revision,
        message,
        files_only: filesOnly,
        response_language: locale(),
      },
      onEvent,
      unreachable,
    ),
};
