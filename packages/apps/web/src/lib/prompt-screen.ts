import { ApiError, request } from './api';
import type { components } from './api/schema.gen';

type Schemas = components['schemas'];
/** What the functions run, what the deployment pinned, and every application made. */
export type PromptState = Schemas['PromptState'];
export type PromptApplication = Schemas['Application'];
/** A stored set: every prompt's text, and the names that differ from the deployment's. */
export type PromptSet = Schemas['PromptSet'];

/** Why the API refused an edited prompt (core/prompts.checked_edit). */
export type PromptRefusal = 'unknown' | 'locked' | 'empty' | 'placeholders' | 'includes';
const REFUSALS: readonly PromptRefusal[] = [
  'unknown',
  'locked',
  'empty',
  'placeholders',
  'includes',
];

export const promptKeys = {
  state: ['prompts', 'state'] as const,
  set: (id: string) => ['prompts', 'sets', id] as const,
};

export const promptsApi = {
  state: (signal?: AbortSignal) => request<PromptState>('/prompts', { signal }),
  set: (id: string, signal?: AbortSignal) =>
    request<PromptSet>(`/prompts/sets/${encodeURIComponent(id)}`, { signal }),
  /** A new set: `base` with `changes`. Production is unchanged until it is applied. */
  store: (base: string, changes: Record<string, string>) =>
    request<{ id: string }>('/prompts/sets', {
      method: 'POST',
      body: JSON.stringify({ base, changes }),
    }),
  /** Every function runs `setId` within about 30 s; `revision` is the state that was seen. */
  apply: (setId: string, revision: number) =>
    request<PromptState>('/prompts/apply', {
      method: 'POST',
      body: JSON.stringify({ set_id: setId, revision }),
    }),
};

/** The per-prompt reasons of a refused save (422 { detail: { prompts } }), if it was one. */
export function promptRefusals(error: unknown): Record<string, PromptRefusal> {
  if (!(error instanceof ApiError) || error.status !== 422) return {};
  const prompts = (error.detail as { prompts?: unknown } | undefined)?.prompts;
  if (!prompts || typeof prompts !== 'object') return {};
  return Object.fromEntries(
    Object.entries(prompts).filter((entry): entry is [string, PromptRefusal] =>
      REFUSALS.includes(entry[1]),
    ),
  );
}

// The order the product's parts come in; any other part follows, by name.
const GROUPS = ['question', 'query', 'documents', 'knowledge', 'analysis', 'evaluation', 'mcp'];

/** Prompt names grouped by their first path segment ("query/intent/system" → query). */
export function promptGroups(names: Iterable<string>): { group: string; names: string[] }[] {
  const groups = new Map<string, string[]>();
  for (const name of [...names].sort()) {
    const group = name.split('/')[0];
    groups.set(group, [...(groups.get(group) ?? []), name]);
  }
  const rank = (group: string) => {
    const at = GROUPS.indexOf(group);
    return at === -1 ? GROUPS.length : at;
  };
  return [...groups]
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([group, names]) => ({ group, names }));
}

// As core/prompts: a `{name}` the code fills (not a doubled literal brace), and the
// `{{> other/prompt}}` lines it expands.
const PLACEHOLDER = /(?<!\{)\{([a-z_]+)\}(?!\})/g;
const INCLUDE = /\{\{> ([a-z0-9/_-]+)\}\}/g;

/** The parts of a prompt's text an edit must keep: its placeholders and included prompts. */
export function keptParts(text: string): { placeholders: string[]; includes: string[] } {
  const unique = (pattern: RegExp, shown: (match: string) => string) =>
    [...new Set([...text.matchAll(pattern)].map((m) => m[1]))].sort().map(shown);
  return {
    placeholders: unique(PLACEHOLDER, (name) => `{${name}}`),
    includes: unique(INCLUDE, (name) => `{{> ${name}}}`),
  };
}

/** A set id as it is shown: its first 12 characters. */
export const shortId = (id: string) => id.slice(0, 12);
