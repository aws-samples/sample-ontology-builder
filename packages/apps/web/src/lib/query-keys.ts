/**
 * Every query's key, as a tree: a project's reads sit under `project(id)`, and all that a
 * knowledge version decides sits under `knowledge.all(id)`. Invalidating a branch reaches
 * every read beneath it, so a change applied, an analysis finished or a version restored
 * invalidates `knowledge.all` once and nothing that depends on it is left stale.
 */
const project = (projectId: string) => ['project', projectId] as const;
const knowledge = (projectId: string) => [...project(projectId), 'knowledge'] as const;
const source = (projectId: string, sourceId: string) =>
  [...project(projectId), 'sources', sourceId] as const;
const document = (projectId: string, documentId: string) =>
  [...project(projectId), 'documents', documentId] as const;
const review = (projectId: string) => [...project(projectId), 'knowledge-review'] as const;

export const keys = {
  /** The projects a person has: the list. */
  projects: ['projects'] as const,
  /** Everything read of one project. */
  project,
  /** The gap queue: what the answers could not say, gathered for editors. */
  gaps: (projectId: string) => [...project(projectId), 'gaps'] as const,
  /** An answer's words rewritten in another language (they belong to the project). */
  answerWording: (projectId: string, questionId: string, ...of: unknown[]) =>
    [...project(projectId), 'answer-wording', questionId, ...of] as const,
  /** A source graph node's evidence, at the analysis version it was read from. */
  sourceEvidence: (projectId: string, ...of: unknown[]) =>
    [...project(projectId), 'source-knowledge-evidence', ...of] as const,
  projectGraph: (projectId: string) => [...knowledge(projectId), 'project-graph'] as const,
  projectDetail: (projectId: string) => [...project(projectId), 'detail'] as const,
  decisions: (projectId: string, ...of: unknown[]) =>
    [...knowledge(projectId), 'decisions', ...of] as const,
  decisionStates: (projectId: string, ...of: unknown[]) =>
    [...knowledge(projectId), 'decision-states', ...of] as const,
  review: {
    all: review,
    settings: (projectId: string) => [...review(projectId), 'settings'] as const,
    cases: (projectId: string, ...of: unknown[]) => [...review(projectId), 'cases', ...of] as const,
    case: (projectId: string, id: string, ...of: unknown[]) =>
      [...review(projectId), 'case', id, ...of] as const,
    history: (projectId: string, id: string, ...of: unknown[]) =>
      [...review(projectId), 'history', id, ...of] as const,
    suggestions: (projectId: string, id: string) =>
      [...review(projectId), 'suggestions', id] as const,
    sources: (projectId: string, id: string, revision: number, after: string) =>
      [...review(projectId), 'sources', id, revision, after] as const,
    dependency: (projectId: string, id: string, after: string) =>
      [...review(projectId), 'dependency', id, after] as const,
    impact: (projectId: string, id: string) => [...review(projectId), 'impact', id] as const,
    tools: (projectId: string, ...of: unknown[]) => [...review(projectId), 'tools', ...of] as const,
    automation: (projectId: string) => [...review(projectId), 'automation'] as const,
  },

  sources: (projectId: string) => [...project(projectId), 'sources'] as const,
  source,
  sourceTrust: (projectId: string) => [...project(projectId), 'source-trust'] as const,
  /** The DBs of the account Knoria can make a connection to, and the connections it made. */
  connectionDiscovery: (projectId: string) =>
    [...project(projectId), 'connection-discovery'] as const,
  connections: (projectId: string) => [...project(projectId), 'connections'] as const,
  connection: (projectId: string, connectionId: string) =>
    [...project(projectId), 'connections', connectionId] as const,
  catalog: (projectId: string, sourceId: string, at: string | undefined) =>
    [...source(projectId, sourceId), 'catalog', at] as const,
  analyses: (projectId: string, sourceId: string) =>
    [...source(projectId, sourceId), 'analyses'] as const,
  /** One latest run; never populate the full analysis history with this response. */
  latestAnalysis: (projectId: string, sourceId: string) =>
    [...source(projectId, sourceId), 'analyses', 'latest'] as const,
  analysisProgress: (projectId: string, sourceId: string, runId: string) =>
    [...source(projectId, sourceId), 'analysis-progress', runId] as const,
  sourceContextOptions: (projectId: string) => [...project(projectId), 'context-options'] as const,
  sourceContextDrafts: (projectId: string) => [...project(projectId), 'context-drafts'] as const,
  sourceContext: (projectId: string, sourceId: string) =>
    [...source(projectId, sourceId), 'context'] as const,
  contextDraft: (projectId: string, id: string) => [...project(projectId), 'context', id] as const,
  contextBindings: (projectId: string, id: string, ...filters: unknown[]) =>
    [...project(projectId), 'context', id, 'bindings', ...filters] as const,

  knowledge: {
    /** Every read a knowledge version decides: invalidate this when the knowledge changes. */
    all: knowledge,
    active: (projectId: string) => [...knowledge(projectId), 'active'] as const,
    at: (projectId: string, version: number | null | undefined) =>
      [...knowledge(projectId), 'version', version] as const,
    versions: (projectId: string) => [...knowledge(projectId), 'versions'] as const,
    versionChanges: (projectId: string, version: number) =>
      [...knowledge(projectId), 'versions', version, 'changes'] as const,
    recent: (projectId: string) => [...knowledge(projectId), 'recent'] as const,
    translations: (projectId: string) => [...knowledge(projectId), 'translations'] as const,
    changes: (projectId: string) => [...knowledge(projectId), 'changes'] as const,
    impact: (projectId: string, ...of: unknown[]) =>
      [...knowledge(projectId), 'impact', ...of] as const,
    chats: (projectId: string) => [...knowledge(projectId), 'chats'] as const,
    chat: (projectId: string, chatId: string | null) =>
      [...knowledge(projectId), 'chats', chatId] as const,
  },

  documents: (projectId: string) => [...project(projectId), 'documents'] as const,
  documentTranslations: (projectId: string) =>
    [...project(projectId), 'documents', 'translations'] as const,
  document,
  documentPart: (projectId: string, documentId: string, part: string, ...of: unknown[]) =>
    [...document(projectId, documentId), part, ...of] as const,

  conversations: (projectId: string) => [...project(projectId), 'conversations'] as const,
  conversation: (projectId: string, conversationId: string | null) =>
    [...project(projectId), 'conversations', conversationId] as const,
  agentAvailability: (projectId: string) => [...project(projectId), 'agent-availability'] as const,
  agentTurns: (projectId: string, conversationId: string | null) =>
    [...project(projectId), 'agent-turns', conversationId] as const,
  /** What the composer offers: the models a question may be answered with, and stopping. */
  questionOptions: (projectId: string) => [...project(projectId), 'question-options'] as const,
  verified: (projectId: string) => [...project(projectId), 'verified'] as const,
  /** The file of every row of a cut answer: whether it is made. */
  fullResult: (projectId: string, questionId: string) =>
    [...project(projectId), 'full-result', questionId] as const,
  /** One question of a conversation, read on its own while it runs. */
  question: (projectId: string, conversationId: string, questionId: string) =>
    [...project(projectId), 'conversations', conversationId, 'question', questionId] as const,

  fallthroughs: (projectId: string, ...of: unknown[]) =>
    [...project(projectId), 'fallthroughs', ...of] as const,
};
