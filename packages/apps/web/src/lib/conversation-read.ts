import { ApiError } from './api';
import type { Question } from './questions';

export type ConversationRead = {
  questions: Question[];
  /** Mirrors the client-owned epoch for rendering; cache eviction cannot reset access. */
  accessEpoch?: symbol;
  /** A failed access/membership read blocks cached and streamed projections until a fresh read. */
  blockedRead?: { token: symbol; error: unknown };
};

type AccessEpochs = { initial: symbol; changed: Map<string, symbol> };
const clients = new WeakMap<object, AccessEpochs>();
function epochs(client: object): AccessEpochs {
  let known = clients.get(client);
  if (!known) {
    known = { initial: Symbol('conversation-client'), changed: new Map() };
    clients.set(client, known);
  }
  return known;
}
const scope = (project: string, conversation: string | null) =>
  JSON.stringify([project, conversation]);

/** A query client's identity and revocations survive individual query cache eviction. */
export function conversationEpoch(
  client: object,
  project: string,
  conversation: string | null,
): symbol {
  const known = epochs(client);
  return known.changed.get(scope(project, conversation)) ?? known.initial;
}
/** Capture epochs for a project metadata list before the request leaves. */
export function snapshotConversationEpochs(
  client: object,
  project: string,
): (conversation: string) => symbol {
  const known = epochs(client);
  const snapshot = new Map(known.changed);
  return (conversation) => snapshot.get(scope(project, conversation)) ?? known.initial;
}
export function revokeConversationEpoch(
  client: object,
  project: string,
  conversation: string,
): symbol {
  const epoch = Symbol('conversation-denied');
  epochs(client).changed.set(scope(project, conversation), epoch);
  return epoch;
}

export function transientConversationError(error: unknown): boolean {
  if (error instanceof ApiError)
    return (
      error.status === 408 || error.status === 429 || (error.status >= 500 && error.status < 600)
    );
  return error instanceof Error;
}

export const blockedConversationRead = (
  error: unknown,
  token = Symbol('conversation-read-denied'),
): ConversationRead => ({
  questions: [],
  accessEpoch: token,
  blockedRead: { token, error },
});
