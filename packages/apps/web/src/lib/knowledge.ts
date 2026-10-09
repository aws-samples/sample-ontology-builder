import i18n from '../i18n';
import { request } from './api';

export type ColumnRole =
  'identifier' | 'code' | 'dimension' | 'time' | 'measure' | 'attribute' | 'other';

/** "entity": rows referring to what is marked are left out too; "row": these rows alone. */
export type ExclusionScope = 'entity' | 'row';

export type ColumnKnowledge = {
  name: string;
  type: string;
  label: string;
  description: string;
  role: ColumnRole;
  synonyms: string[];
  unit: string | null;
  partition_key: boolean;
  code_domain: string | null;
  values: string[];
  excludes_rows_when: string | null;
  excluded_rows: number | null;
  proposed_exclusion?: string | null;
  /** The analysis run that proposed it. */
  proposed_exclusion_by?: string | null;
  /** Whom the exclusion is about, as a person confirmed it. */
  exclusion_scope?: ExclusionScope | null;
  /** Whom the analysis said it is about, and why: waits for a person to confirm. */
  proposed_exclusion_scope?: ExclusionScope | null;
  proposed_exclusion_scope_reason?: string | null;
  proposed_exclusion_scope_by?: string | null;
  /** The value written instead of NULL, as a person confirmed it. */
  no_value_marker?: string | null;
  /** One the analysis measured on the profile, with the share of sampled values it takes. */
  proposed_no_value_marker?: string | null;
  proposed_no_value_share?: number | null;
  proposed_no_value_marker_by?: string | null;
};

export type TableKnowledge = {
  id: string;
  source_id: string;
  database: string;
  name: string;
  label: string;
  description: string;
  role: 'event' | 'snapshot' | 'dimension' | 'dictionary' | 'other';
  grain: string;
  temporal_partition_keys: string[];
  latest_partition: Record<string, string>;
  rows: number | null;
  columns: ColumnKnowledge[];
  key_columns: string[];
  key_verified: boolean;
};

export type JoinKnowledge = {
  id: string;
  child_table: string;
  parent_table: string;
  pairs: [string, string][];
  parent_conditions: [string, string][];
  cardinality: 'N:1' | '1:1';
  inner_safe: boolean;
  coverage: number | null;
};

export type CodeDomain = {
  id: string;
  table: string;
  code_column: string;
  label_column: string | null;
  conditions: [string, string][];
  values: Record<string, string>;
};

export type MetricFilter = { column: string; op: string; value: string | string[] };

export type MetricKnowledge = {
  id: string;
  name: string;
  label: string;
  description: string;
  synonyms: string[];
  table: string;
  aggregation:
    'sum' | 'avg' | 'min' | 'max' | 'count' | 'count_distinct' | 'median' | 'p90' | 'p95' | 'p99';
  target_column: string | null;
  filters: MetricFilter[];
  time_column: string | null;
  /** A ratio: the metric (its id) this one's value is divided by. */
  divide_by?: string | null;
  unknowns: string[];
  status: 'valid' | 'invalid';
  problems: string[];
  /** Why its last check has no verdict (the engine turned it away): `status` is held. */
  unverified?: string | null;
  proposed: MetricKnowledge | null;
  /** The analysis run that proposed it. */
  proposed_by?: string | null;
};

export type TermKnowledge = {
  term: string;
  meaning: string;
  refers: { table?: string | null; column?: string | null; values?: string[] }[];
  synonyms: string[];
  source: string;
  added_by: string;
  added_at: string;
};

/** A business thing (유저, 결제, 상품 …) and the columns that identify one, across tables. */
/** Where a concept appears: columns of a table holding one instance's key. */
export type ConceptBinding = {
  table: string;
  /** In the order of the concept's key. */
  columns: string[];
  /** The table's rows are the instances, not mentions of them. */
  identity: boolean;
  /** The measured join it was found through; null: the analysis said so. */
  join: string | null;
  coverage: number | null;
  /** False: a key of another shape, so not joined up with the concept's instances. */
  aligned: boolean;
};

export type ConceptKnowledge = {
  name: string;
  label: string;
  synonyms: string[];
  description?: string;
  /** `document:{id}` for a concept a document introduced; empty for one from the data. */
  source?: string;
  /** `database.table.column` references the analysis or a person claimed. */
  identifiers: string[];
  bindings: ConceptBinding[];
  key_size: number;
  problems: string[];
};

/** Each `subject` instance has one `object`, through columns of the subject's own table. */
export type ConceptRelation = {
  id: string;
  subject: string;
  object: string;
  table: string;
  columns: string[];
  label: string;
  join: string | null;
  coverage: number | null;
};

/** A kind of relation documents state between instances (담당한다, 출시했다). */
export type RelationType = {
  name: string;
  label: string;
  description: string;
  domain: string;
  range: string;
  source: string;
};

/**
 * Two metrics named as one figure that count one entity on two tables, measured by day
 * (knowledge/definitions.py): `agree` false, two definitions of one figure, for a person
 * to decide which is the project's; `smaller` the smaller count on every day they differ
 * (a smaller count, not a subset).
 */
export type DefinitionPair = {
  metrics: [string, string];
  days: { day: string; values: [number | null, number | null] }[];
  agree: boolean | null;
  smaller: string | null;
  decided: string | null;
};

export type KnowledgeSnapshot = {
  project_id: string;
  version: number;
  created_at: string;
  tables: TableKnowledge[];
  joins: JoinKnowledge[];
  code_domains: CodeDomain[];
  metrics: MetricKnowledge[];
  concepts?: ConceptKnowledge[];
  relation_types?: RelationType[];
  concept_relations?: ConceptRelation[];
  terms?: TermKnowledge[];
  definition_pairs?: DefinitionPair[];
};

export type KnowledgeVersion = {
  version: number;
  created_at: string;
  origin: string;
  applied: 'automatic' | 'approved';
  tables: number;
  joins: number;
  metrics: number;
  valid_metrics: number;
  graph_loaded: boolean;
  /** A candidate waits for an operator to promote or discard it; it was never active. */
  status?: 'published' | 'candidate' | 'discarded';
};

export type Change =
  | { kind: 'table.update'; table: string; label?: string; description?: string }
  | {
      kind: 'column.update';
      table: string;
      column: string;
      label?: string;
      description?: string;
      synonyms?: string[];
      /** Confirms the value the column writes instead of NULL. */
      no_value_marker?: string;
      /** Declines one: the proposal, or the marker in force. */
      declined_no_value_marker?: string;
    }
  | {
      kind: 'exclusion.set';
      table: string;
      column: string;
      value: string | null;
      /** Whom the rule is about, as confirmed; left out, as proposed. */
      scope?: ExclusionScope | null;
    }
  | { kind: 'exclusion.reject'; table: string; column: string }
  | { kind: 'definition.decide'; metrics: [string, string]; metric: string }
  | { kind: 'definition.undecide'; metrics: [string, string] }
  | {
      kind: 'metric.update';
      metric: string;
      label?: string;
      description?: string;
      synonyms?: string[];
      aggregation?: MetricKnowledge['aggregation'];
      target_column?: string;
      filters?: MetricFilter[];
      time_column?: string;
      divide_by?: string;
      clear_target?: boolean;
      clear_time?: boolean;
      clear_divide_by?: boolean;
    }
  | {
      kind: 'metric.add';
      table: string;
      name: string;
      definition: {
        label: string;
        description?: string;
        synonyms?: string[];
        aggregation: MetricKnowledge['aggregation'];
        target_column?: string | null;
        filters?: MetricFilter[];
        time_column?: string | null;
        divide_by?: string | null;
      };
    }
  | { kind: 'metric.remove'; metric: string }
  | { kind: 'proposal.accept'; metric: string }
  | { kind: 'proposal.reject'; metric: string }
  | { kind: 'term.add'; term: TermKnowledge }
  | { kind: 'term.update'; term: string; meaning?: string; synonyms?: string[] }
  | { kind: 'term.remove'; term: string }
  | { kind: 'join.remove'; join: string }
  | { kind: 'concept.update'; concept: string; label?: string; synonyms?: string[] }
  | {
      kind: 'concept.add';
      name: string;
      label: string;
      synonyms: string[];
      description?: string;
      source?: string;
    }
  | { kind: 'relation_type.add'; relation: RelationType }
  | { kind: 'relation_type.remove'; name: string }
  | { kind: 'concept.remove'; concept: string }
  | { kind: 'concept.merge'; concept: string; into: string }
  | { kind: 'concept.bind'; concept: string; table: string; columns: string[] }
  | { kind: 'concept.unbind'; concept: string; table: string; columns: string[] };

export type ChangeSet = {
  id: string;
  title: string;
  changes: Change[];
  status: 'pending' | 'applied' | 'discarded';
  author: string;
  created_at: string;
  base_version: number;
  applied_version: number | null;
  decided_by: string | null;
  /** `conversation:{id}` for a word taught in a conversation; empty for an edit. */
  origin?: string;
  evidence?: string[];
  evidence_by_change?: Record<string, string[]>;
};

const project = (projectId: string) => `/projects/${encodeURIComponent(projectId)}`;

/** A record a change reaches: added, removed, changed, or resting on one that is. */
export type Reached = {
  kind:
    | 'table'
    | 'column'
    | 'join'
    | 'code_list'
    | 'concept'
    | 'relation'
    | 'relation_type'
    | 'metric'
    | 'term';
  id: string;
  label: string;
  how: 'added' | 'removed' | 'changed' | 'depends';
  through: string;
};

/** A question people asked, read again on the candidate knowledge. */
export type Reread = {
  question_id: string;
  question: string;
  confirmed: boolean;
  how: 'same' | 'changes' | 'breaks' | 'mends';
  before_sql: string;
  after_sql: string;
  error: string;
  compared: {
    columns: string[];
    before: (string | null)[][];
    after: (string | null)[][];
    same: boolean | null;
    error: string;
  } | null;
};

/** What a change would do, before it is applied. Mirrors knoria_api/knowledge_impact.py. */
export type Impact = {
  base_version: number;
  reached: Reached[];
  reached_total: number;
  questions_read: number;
  counts: Record<Reread['how'], number>;
  differing: Reread[];
  safe: boolean;
  /** Names this reading of the impact: sent back with an apply, refused if it is stale. */
  impact_token: string;
  confirmed_read?: number;
  results_compared?: number;
  results_unchecked?: number;
  conflicts?: { target: string; fields: string[] }[];
};

/** A user's acknowledgement joins two separate readings without changing the API impact model. */
export type ReviewedImpact = Impact & {
  evaluation_id?: string | null;
  evaluation_revision?: number | null;
  acknowledge_unverified?: boolean;
};

export type VersionChanges = {
  version: KnowledgeVersion;
  previous: number | null;
  sources: { id: string; title: string; origin: string; author: string }[];
  reached: Reached[];
};

/**
 * The graph nodes a reached record lights (its concept, term or table), each as new or as
 * changed; a node both new and changed is new.
 */
export function reachedNodes(
  reached: Reached[],
  snapshot: KnowledgeSnapshot,
): Map<string, 'added' | 'changed'> {
  const nodes = new Map<string, 'added' | 'changed'>();
  const light = (node: string, how: Reached['how']) => {
    if (how === 'added') nodes.set(node, 'added');
    else if (!nodes.has(node)) nodes.set(node, 'changed');
  };
  for (const r of reached) {
    if (r.kind === 'concept') light(`c:${r.id}`, r.how);
    else if (r.kind === 'term') light(`w:${r.id}`, r.how);
    else if (r.kind === 'metric') {
      const metric = snapshot.metrics.find((m) => m.id === r.id);
      if (metric) light(`t:${metric.table}`, 'changed');
    } else if (r.kind === 'relation') {
      const relation = snapshot.concept_relations?.find((c) => c.id === r.id);
      if (relation) [relation.subject, relation.object].forEach((c) => light(`c:${c}`, 'changed'));
    } else if (r.kind === 'relation_type') {
      const kind = snapshot.relation_types?.find((k) => k.name === r.id);
      if (kind) [kind.domain, kind.range].forEach((c) => light(`c:${c}`, 'changed'));
    }
  }
  return nodes;
}

/** What one change is about, so two that say the same thing can be found. */
function changeKey(change: Change): string {
  switch (change.kind) {
    case 'term.add':
      return `term:${change.term.term}`;
    case 'term.update':
    case 'term.remove':
      return `term:${change.term}`;
    case 'concept.add':
      return `concept:${change.name}`;
    case 'relation_type.add':
      return `relation_type:${change.relation.name}`;
    case 'relation_type.remove':
      return `relation_type:${change.name}`;
    case 'metric.add':
      return `metric:${change.table}.${change.name}`;
    case 'column.update':
    case 'exclusion.set':
    case 'exclusion.reject':
      return `column:${change.table}.${change.column}`;
    case 'table.update':
      return `table:${change.table}`;
    case 'join.remove':
      return `join:${change.join}`;
    case 'concept.merge':
    case 'concept.bind':
    case 'concept.unbind':
    case 'concept.update':
    case 'concept.remove':
      return `concept:${change.concept}`;
    case 'definition.decide':
    case 'definition.undecide':
      return `definition:${change.metrics.join('|')}`;
    default:
      return `metric:${change.metric}`;
  }
}

/** What two or more waiting change sets each say about one thing. */
export type Overlap = {
  /** The thing, as `kind:id` (a column, a metric, a term …). */
  key: string;
  /** Each set's change about it, in the order the sets wait. */
  entries: { set: ChangeSet; change: Change }[];
  /** Whether they all say the same. */
  same: boolean;
};

/** The things more than one waiting change set says something about. */
export function overlapGroups(pending: ChangeSet[]): Overlap[] {
  const about = new Map<string, { set: ChangeSet; change: Change }[]>();
  for (const set of pending) {
    for (const change of set.changes) {
      const key = changeKey(change);
      about.set(key, [...(about.get(key) ?? []), { set, change }]);
    }
  }
  return [...about]
    .filter(([, entries]) => new Set(entries.map((e) => e.set.id)).size > 1)
    .map(([key, entries]) => ({
      key,
      entries,
      same: entries.every((e) => JSON.stringify(e.change) === JSON.stringify(entries[0].change)),
    }));
}

/** Waiting change sets that say something another waiting set also says. */
export function overlapping(pending: ChangeSet[]): ChangeSet[] {
  const shared = new Set(overlapGroups(pending).flatMap((o) => o.entries.map((e) => e.set.id)));
  return pending.filter((set) => shared.has(set.id));
}

/** The thing an overlap is about, in words: its kind and its name in the knowledge. */
export function overlapSubject(key: string, snapshot: KnowledgeSnapshot): string {
  const at = key.indexOf(':');
  const kind = key.slice(0, at);
  const id = key.slice(at + 1);
  const table = (tableId: string) => {
    const found = snapshot.tables.find((t) => t.id === tableId);
    return found ? tableTitle(found) : tableId;
  };
  const name = (() => {
    switch (kind) {
      case 'column': {
        const dot = id.lastIndexOf('.');
        const tableId = id.slice(0, dot);
        const found = snapshot.tables.find((t) => t.id === tableId);
        return `${table(tableId)} · ${columnName(found, id.slice(dot + 1))}`;
      }
      case 'metric':
        return snapshot.metrics.find((m) => m.id === id)?.label ?? id;
      case 'table':
        return table(id);
      case 'concept':
        return snapshot.concepts?.find((c) => c.name === id)?.label ?? id;
      default:
        return id;
    }
  })();
  return `${i18n.t(`knowledge:impact.kind.${kind as Reached['kind']}`, { defaultValue: kind })} ${name}`;
}

export function reviewReading(read: ReviewedImpact) {
  return {
    base_version: read.base_version,
    impact_token: read.impact_token,
    ...(read.evaluation_id
      ? {
          evaluation_id: read.evaluation_id,
          evaluation_revision: read.evaluation_revision,
          acknowledge_unverified: read.acknowledge_unverified ?? false,
        }
      : {}),
  };
}

export const knowledgeApi = {
  /** What `changes`, with the waiting sets `applies`, would do; `run` compares results too. */
  impact: (projectId: string, body: { changes: Change[]; applies: string[]; run: boolean }) =>
    request<Impact>(`${project(projectId)}/knowledge/impact`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  versionChanges: (projectId: string, version: number) =>
    request<VersionChanges>(`${project(projectId)}/knowledge/versions/${version}/changes`),
  /** An earlier version, published again as the newest. */
  restore: (projectId: string, version: number) =>
    request<KnowledgeVersion>(`${project(projectId)}/knowledge/versions/${version}/restore`, {
      method: 'POST',
    }),
  /** What the knowledge gained in the last `days`. */
  recent: (projectId: string, days = 7) =>
    request<{ since: number | null; reached: Reached[] }>(
      `${project(projectId)}/knowledge/recent?days=${days}`,
    ),
  active: (projectId: string) =>
    request<{ version: KnowledgeVersion; snapshot: KnowledgeSnapshot }>(
      `${project(projectId)}/knowledge`,
    ),
  versions: (projectId: string) =>
    request<{ versions: KnowledgeVersion[] }>(`${project(projectId)}/knowledge/versions`),
  /** An earlier version as it was published. */
  version: (projectId: string, version: number) =>
    request<{ version: KnowledgeVersion; snapshot: KnowledgeSnapshot }>(
      `${project(projectId)}/knowledge/versions/${version}`,
    ),
  /** The change sets waiting for review, all of them: the history is paged (`next`) and
   * read by no screen yet. */
  changes: (projectId: string) =>
    request<{ changes: ChangeSet[] }>(`${project(projectId)}/knowledge/changes?status=pending`),
  propose: (
    projectId: string,
    body: {
      title: string;
      changes: Change[];
      apply: boolean;
      /** The version the draft was checked on: refused (409) if the knowledge has moved on. */
      base_version?: number | null;
      /** The impact the person read before applying: refused (409) if it no longer holds. */
      impact_token?: string | null;
      evaluation_id?: string | null;
      evaluation_revision?: number | null;
      acknowledge_unverified?: boolean;
    },
  ) =>
    request<ChangeSet>(`${project(projectId)}/knowledge/changes`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  applyChange: (projectId: string, id: string, review: ReturnType<typeof reviewReading>) =>
    request<ChangeSet>(`${project(projectId)}/knowledge/changes/${encodeURIComponent(id)}/apply`, {
      method: 'POST',
      body: JSON.stringify(review),
    }),
  /** Several pending change sets as one new version. */
  applyTogether: (projectId: string, ids: string[], review: ReturnType<typeof reviewReading>) =>
    request<{ changes: ChangeSet[] }>(`${project(projectId)}/knowledge/changes/apply`, {
      method: 'POST',
      body: JSON.stringify({ ids, ...review }),
    }),
  discardChange: (projectId: string, id: string) =>
    request<ChangeSet>(
      `${project(projectId)}/knowledge/changes/${encodeURIComponent(id)}/discard`,
      { method: 'POST' },
    ),
};

/** A change in words, for the review before it is applied. */
export function describeChange(change: Change, snapshot: KnowledgeSnapshot): string {
  const t = i18n.t.bind(i18n);
  const table = (id: string) => {
    const found = snapshot.tables.find((t) => t.id === id);
    return found ? tableTitle(found) : id;
  };
  const metric = (id: string) => snapshot.metrics.find((m) => m.id === id)?.label ?? id;
  const concept = (name: string) => snapshot.concepts?.find((c) => c.name === name)?.label ?? name;
  const none = t('knowledge:change.none');
  switch (change.kind) {
    case 'table.update':
      return `${table(change.table)}: ${[
        change.label && t('knowledge:change.nameTo', { label: change.label }),
        change.description !== undefined && t('knowledge:change.descriptionEdited'),
      ]
        .filter(Boolean)
        .join(', ')}`;
    case 'column.update':
      return `${table(change.table)}.${change.column}: ${[
        change.label && t('knowledge:change.nameTo', { label: change.label }),
        change.description !== undefined && t('knowledge:change.descriptionEdited'),
        change.synonyms &&
          t('knowledge:change.synonyms', { list: change.synonyms.join(', ') || none }),
        change.no_value_marker !== undefined &&
          t('knowledge:change.noValueSet', { value: change.no_value_marker }),
        change.declined_no_value_marker !== undefined &&
          t('knowledge:change.noValueDeclined', { value: change.declined_no_value_marker }),
      ]
        .filter(Boolean)
        .join(', ')}`;
    case 'exclusion.set':
      return change.value === null
        ? t('knowledge:change.exclusionCleared', {
            table: table(change.table),
            column: change.column,
          })
        : t('knowledge:change.exclusionSet', {
            table: table(change.table),
            column: change.column,
            value: change.value,
          }) +
            (change.scope
              ? ` (${t('knowledge:change.exclusionScope', { scope: t(`knowledge:scope.${change.scope}`) })})`
              : '');
    case 'exclusion.reject':
      return t('knowledge:change.exclusionRejected', {
        table: table(change.table),
        column: change.column,
      });
    case 'definition.decide':
      return t('knowledge:change.definitionDecided', {
        metric: metric(change.metric),
        table: table(snapshot.metrics.find((m) => m.id === change.metric)?.table ?? ''),
      });
    case 'definition.undecide':
      return t('knowledge:change.definitionUndecided', {
        metrics: change.metrics.map(metric).join(', '),
      });
    case 'metric.update': {
      // What it changes, in the metric's own terms: a proposal is read before it is accepted.
      const found = snapshot.metrics.find((m) => m.id === change.metric);
      const on = snapshot.tables.find((t) => t.id === found?.table);
      const parts = [
        change.label && t('knowledge:change.nameTo', { label: change.label }),
        change.aggregation &&
          t('knowledge:change.aggregationTo', { aggregation: AGGREGATION[change.aggregation] }),
        change.target_column &&
          t('knowledge:change.targetTo', { column: columnName(on, change.target_column) }),
        change.filters &&
          t('knowledge:change.filtersTo', {
            filters:
              change.filters
                .map(
                  (f) =>
                    `${columnName(on, f.column)} ${f.op} ${Array.isArray(f.value) ? f.value.join(', ') : f.value}`,
                )
                .join(' · ') || none,
          }),
        change.time_column &&
          t('knowledge:change.timeTo', { column: columnName(on, change.time_column) }),
        change.divide_by &&
          t('knowledge:change.denominatorTo', { metric: metric(change.divide_by) }),
        change.clear_divide_by && t('knowledge:change.denominatorCleared'),
        change.synonyms && t('knowledge:change.otherNamesTo', { list: change.synonyms.join(', ') }),
        change.description && t('knowledge:change.descriptionEdited'),
      ].filter(Boolean);
      return t('knowledge:change.metricUpdate', {
        metric: metric(change.metric),
        parts: parts.join(' · ') || t('knowledge:change.edited'),
      });
    }
    case 'metric.add':
      return t('knowledge:change.metricAdd', {
        label: change.definition.label,
        table: table(change.table),
      });
    case 'metric.remove':
      return t('knowledge:change.metricRemove', { metric: metric(change.metric) });
    case 'proposal.accept':
      return t('knowledge:change.proposalAccept', { metric: metric(change.metric) });
    case 'proposal.reject':
      return t('knowledge:change.proposalReject', { metric: metric(change.metric) });
    case 'term.add':
      return t('knowledge:change.termAdd', {
        term: change.term.term,
        meaning: change.term.meaning,
      });
    case 'term.update':
      return t('knowledge:change.termUpdate', { term: change.term });
    case 'term.remove':
      return t('knowledge:change.termRemove', { term: change.term });
    case 'join.remove':
      return t('knowledge:change.joinRemove', { join: change.join });
    case 'concept.update':
      return t('knowledge:change.conceptUpdate', { concept: concept(change.concept) });
    case 'concept.add':
      return change.description
        ? t('knowledge:change.conceptAddDescribed', {
            label: change.label,
            description: change.description,
          })
        : t('knowledge:change.conceptAdd', { label: change.label });
    case 'relation_type.add':
      return t('knowledge:change.relationTypeAdd', {
        domain: concept(change.relation.domain),
        label: change.relation.label,
        range: concept(change.relation.range),
      });
    case 'relation_type.remove':
      return t('knowledge:change.relationTypeRemove', {
        label: snapshot.relation_types?.find((r) => r.name === change.name)?.label ?? change.name,
      });
    case 'concept.remove':
      return t('knowledge:change.conceptRemove', { concept: concept(change.concept) });
    case 'concept.merge':
      return t('knowledge:change.conceptMerge', {
        concept: concept(change.concept),
        into: concept(change.into),
      });
    case 'concept.bind':
      return t('knowledge:change.conceptBind', {
        columns: `${table(change.table)}.${change.columns.join('+')}`,
        concept: concept(change.concept),
      });
    case 'concept.unbind':
      return t('knowledge:change.conceptUnbind', {
        columns: `${table(change.table)}.${change.columns.join('+')}`,
        concept: concept(change.concept),
      });
  }
}

/**
 * Names of roles and computations in the screen's language: each read gives the
 * current one, so these stay plain lookups (TABLE_ROLE[role]) for every caller.
 */
function translated<K extends string>(keys: readonly K[], prefix: string): Record<K, string> {
  const names = {} as Record<K, string>;
  for (const key of keys) {
    Object.defineProperty(names, key, {
      enumerable: true,
      get: () => i18n.t(`${prefix}.${key}` as never),
    });
  }
  return names;
}

export const TABLE_ROLE: Record<TableKnowledge['role'], string> = translated(
  ['event', 'snapshot', 'dimension', 'dictionary', 'other'],
  'knowledge:tableRole',
);

export const COLUMN_ROLE: Record<ColumnRole, string> = translated(
  ['time', 'identifier', 'code', 'dimension', 'measure', 'attribute', 'other'],
  'knowledge:columnRole',
);

export const AGGREGATION: Record<MetricKnowledge['aggregation'], string> = translated(
  ['sum', 'avg', 'min', 'max', 'count', 'count_distinct', 'median', 'p90', 'p95', 'p99'],
  'knowledge:aggregation',
);

/**
 * The metric a ratio is divided by, by its label when the metrics are at hand, else by the
 * last part of its id.
 */
export function denominatorName(id: string, metrics: MetricKnowledge[] = []): string {
  return metrics.find((m) => m.id === id)?.label || id.split('.').slice(-1)[0];
}

/**
 * "금액 합계 · 상태 = 완료 ÷ 회원 수" — a metric's definition in words; a ratio names the
 * metric it is divided by (`metrics`, all of them, gives that metric's label).
 */
export function describeMetric(
  metric: MetricKnowledge,
  table: TableKnowledge | undefined,
  metrics?: MetricKnowledge[],
): string {
  const label = (name: string) => table?.columns.find((c) => c.name === name)?.label || name;
  const what =
    metric.aggregation === 'count' && !metric.target_column
      ? AGGREGATION.count
      : `${label(metric.target_column ?? '')} ${AGGREGATION[metric.aggregation]}`;
  const filters = metric.filters.map(
    (f) => `${label(f.column)} ${f.op} ${Array.isArray(f.value) ? f.value.join(', ') : f.value}`,
  );
  const numerator = [what, ...filters].join(' · ');
  return metric.divide_by
    ? `${numerator} ÷ ${denominatorName(metric.divide_by, metrics)}`
    : numerator;
}

/**
 * A table's name for a card or a heading. Labels the model wrote sometimes run on into
 * a description ("ASR 공통캐릭터마스터 - 캐릭터 생성일, ..."); the title is the part before.
 */
export function tableTitle(table: TableKnowledge): string {
  const label = (table.label || table.name).split(/\s[-—–:]\s|,\s|\.\s/)[0].trim();
  // A trailing "테이블" ("table", as the model often writes it in Korean) is not the title.
  return label.replace(/ ?\uD14C\uC774\uBE14(\uB85C)?$/, '') || table.name;
}

/** "제외유저여부(excl_user_yn)" — a column as people read it, with the name it has. */
export function columnName(table: TableKnowledge | undefined, name: string): string {
  const found = table?.columns.find((c) => c.name === name);
  return found?.label && found.label !== name ? `${found.label}(${name})` : name;
}

/** Whether a metric reads the column: what it adds up, what it filters on, or its time. */
export function metricUses(metric: MetricKnowledge, column: string): boolean {
  return (
    metric.target_column === column ||
    metric.time_column === column ||
    metric.filters.some((f) => f.column === column)
  );
}

/** Something the latest analysis saw differently, waiting for a person to decide. */
export type Proposal =
  | { kind: 'metric'; table: TableKnowledge | undefined; metric: MetricKnowledge }
  | { kind: 'exclusion'; table: TableKnowledge; column: ColumnKnowledge }
  | { kind: 'no_value'; table: TableKnowledge; column: ColumnKnowledge }
  | { kind: 'exclusion_scope'; table: TableKnowledge; column: ColumnKnowledge }
  | {
      kind: 'definition_pair';
      table: TableKnowledge | undefined;
      pair: DefinitionPair;
      metrics: [MetricKnowledge, MetricKnowledge];
      tables: [TableKnowledge | undefined, TableKnowledge | undefined];
    };

/** The analysis run a proposal names; older snapshots did not record it. */
export function proposedBy(proposal: Proposal): string | null {
  switch (proposal.kind) {
    case 'metric':
      return proposal.metric.proposed_by ?? null;
    case 'exclusion':
      return proposal.column.proposed_exclusion_by ?? null;
    case 'exclusion_scope':
      return proposal.column.proposed_exclusion_scope_by ?? null;
    case 'definition_pair':
      return null;
    default:
      return proposal.column.proposed_no_value_marker_by ?? null;
  }
}

export function proposalsOf(
  tables: TableKnowledge[],
  metrics: MetricKnowledge[],
  pairs: DefinitionPair[] = [],
): Proposal[] {
  const byId = new Map(tables.map((t) => [t.id, t]));
  const metricById = new Map(metrics.map((m) => [m.id, m]));
  return [
    ...metrics
      .filter((m) => m.proposed)
      .map((metric) => ({ kind: 'metric' as const, table: byId.get(metric.table), metric })),
    ...tables.flatMap((table) =>
      table.columns
        .filter((c) => Boolean(c.proposed_exclusion))
        .map((column) => ({ kind: 'exclusion' as const, table, column })),
    ),
    ...tables.flatMap((table) =>
      table.columns
        .filter((c) => c.proposed_no_value_marker != null)
        .map((column) => ({ kind: 'no_value' as const, table, column })),
    ),
    ...tables.flatMap((table) =>
      table.columns
        .filter(scopeWaits)
        .map((column) => ({ kind: 'exclusion_scope' as const, table, column })),
    ),
    // Two definitions of one figure measured apart, not decided yet.
    ...pairs.flatMap((pair) => {
      const [a, b] = pair.metrics.map((id) => metricById.get(id));
      if (pair.agree !== false || pair.decided || !a || !b) return [];
      return [
        {
          kind: 'definition_pair' as const,
          table: byId.get(a.table),
          pair,
          metrics: [a, b] as [MetricKnowledge, MetricKnowledge],
          tables: [byId.get(a.table), byId.get(b.table)] as [
            TableKnowledge | undefined,
            TableKnowledge | undefined,
          ],
        },
      ];
    }),
  ];
}

/** One proposal, the same wherever it is shown or pointed at. */
export function proposalKey(proposal: Proposal): string {
  if (proposal.kind === 'metric') return `metric:${proposal.metric.id}`;
  if (proposal.kind === 'definition_pair')
    return `definition_pair:${proposal.pair.metrics.join('|')}`;
  return `${proposal.kind}:${proposal.table.id}.${proposal.column.name}`;
}

/** The table a proposal is about. */
export function proposalTable(proposal: Proposal): string {
  if (proposal.kind === 'metric') return proposal.metric.table;
  if (proposal.kind === 'definition_pair') return proposal.metrics[0].table;
  return proposal.table.id;
}

/**
 * The two answers a person can give a proposal, as the change each queues: taking it, and
 * keeping what is in force (for whom a rule is about: the other of the two).
 */
export function proposalChoices(proposal: Proposal): { accept: Change; reject: Change } {
  switch (proposal.kind) {
    case 'metric':
      return {
        accept: { kind: 'proposal.accept', metric: proposal.metric.id },
        reject: { kind: 'proposal.reject', metric: proposal.metric.id },
      };
    case 'exclusion': {
      const { table, column } = proposal;
      return {
        accept: {
          kind: 'exclusion.set',
          table: table.id,
          column: column.name,
          value: column.proposed_exclusion ?? null,
          ...(column.proposed_exclusion_scope ? { scope: column.proposed_exclusion_scope } : {}),
        },
        reject: { kind: 'exclusion.reject', table: table.id, column: column.name },
      };
    }
    case 'no_value': {
      const { table, column } = proposal;
      const value = column.proposed_no_value_marker ?? '';
      return {
        accept: {
          kind: 'column.update',
          table: table.id,
          column: column.name,
          no_value_marker: value,
        },
        reject: {
          kind: 'column.update',
          table: table.id,
          column: column.name,
          declined_no_value_marker: value,
        },
      };
    }
    case 'exclusion_scope': {
      const { table, column } = proposal;
      const proposed = column.proposed_exclusion_scope ?? 'row';
      const decide = (scope: ExclusionScope): Change => ({
        kind: 'exclusion.set',
        table: table.id,
        column: column.name,
        value: column.excludes_rows_when ?? null,
        scope,
      });
      return { accept: decide(proposed), reject: decide(proposed === 'entity' ? 'row' : 'entity') };
    }
    case 'definition_pair': {
      // Either side may be the project's: "accept" the first of the pair, "reject" the other.
      const { metrics } = proposal.pair;
      const decide = (metric: string): Change => ({ kind: 'definition.decide', metrics, metric });
      return { accept: decide(metrics[0]), reject: decide(metrics[1]) };
    }
  }
}

const sameChange = (a: Change, b: Change) => JSON.stringify(a) === JSON.stringify(b);

/** Choices about one definition replace each other in the draft. */
export function decisionKey(change: Change): string | null {
  if ('metric' in change && change.kind !== 'definition.decide') return `metric:${change.metric}`;
  if (change.kind === 'definition.decide')
    return `definition:${[...change.metrics].sort().join('|')}`;
  if (change.kind === 'exclusion.set' || change.kind === 'exclusion.reject')
    return `exclusion:${change.table}.${change.column}`;
  if (
    change.kind === 'column.update' &&
    (change.no_value_marker !== undefined || change.declined_no_value_marker !== undefined)
  )
    return `no_value:${change.table}.${change.column}`;
  return null;
}

export function proposalFingerprint(proposal: Proposal): string {
  const p = proposal;
  return JSON.stringify([
    proposalKey(p),
    p.kind === 'metric'
      ? [
          p.metric.label,
          p.metric.aggregation,
          p.metric.target_column,
          p.metric.time_column,
          p.metric.filters,
          p.metric.divide_by,
          p.metric.proposed,
        ]
      : p.kind === 'definition_pair'
        ? p.pair
        : [
            p.column.name,
            p.column.label,
            p.column.excludes_rows_when,
            p.column.proposed_exclusion,
            p.column.proposed_exclusion_scope,
            p.column.proposed_no_value_marker,
            p.column.proposed_no_value_share,
          ],
  ]);
}

/** How a proposal has been answered in a draft: taken, kept as it is, or not yet. */
export function proposalAnswer(
  proposal: Proposal,
  draft: readonly Change[],
): 'accept' | 'reject' | 'modified' | null {
  const { accept, reject } = proposalChoices(proposal);
  if (draft.some((c) => sameChange(c, accept))) return 'accept';
  if (draft.some((c) => sameChange(c, reject))) return 'reject';
  if (
    proposal.kind === 'metric' &&
    draft.some((c) => c.kind === 'metric.update' && c.metric === proposal.metric.id)
  )
    return 'modified';
  return null;
}

/** What a change is, in four families a reviewer tells apart at a glance. */
export type ChangeFamily = 'word' | 'metric' | 'rule' | 'shape';

export function changeFamily(change: Change): ChangeFamily {
  if (change.kind.startsWith('term.')) return 'word';
  if (
    change.kind.startsWith('metric.') ||
    change.kind.startsWith('proposal.') ||
    change.kind.startsWith('definition.')
  )
    return 'metric';
  if (
    change.kind.startsWith('exclusion.') ||
    (change.kind === 'column.update' &&
      (change.no_value_marker !== undefined || change.declined_no_value_marker !== undefined))
  )
    return 'rule';
  return 'shape';
}

/**
 * The tables a change reaches in the knowledge in force: the ones it names, the table of a
 * metric, the tables a term refers to, the ends of a join, a concept's bindings.
 */
export function changeTables(change: Change, snapshot: KnowledgeSnapshot): string[] {
  const ofMetric = (id: string) => snapshot.metrics.filter((m) => m.id === id).map((m) => m.table);
  const ofConcept = (name: string) =>
    (snapshot.concepts ?? [])
      .filter((c) => c.name === name)
      .flatMap((c) => c.bindings.map((b) => b.table));
  const ofTerm = (term: TermKnowledge | undefined) =>
    (term?.refers ?? []).map((r) => r.table).filter((t): t is string => Boolean(t));
  const found = (() => {
    switch (change.kind) {
      case 'table.update':
      case 'column.update':
      case 'exclusion.set':
      case 'exclusion.reject':
      case 'metric.add':
      case 'concept.bind':
      case 'concept.unbind':
        return [change.table];
      case 'metric.update':
      case 'metric.remove':
      case 'proposal.accept':
      case 'proposal.reject':
        return ofMetric(change.metric);
      case 'definition.decide':
      case 'definition.undecide':
        return change.metrics.flatMap(ofMetric);
      case 'term.add':
        return ofTerm(change.term);
      case 'term.update':
      case 'term.remove':
        return ofTerm(snapshot.terms?.find((t) => t.term === change.term));
      case 'join.remove':
        return snapshot.joins
          .filter((j) => j.id === change.join)
          .flatMap((j) => [j.child_table, j.parent_table]);
      case 'concept.update':
      case 'concept.remove':
        return ofConcept(change.concept);
      case 'concept.merge':
        return [...ofConcept(change.concept), ...ofConcept(change.into)];
      default:
        return [];
    }
  })();
  return [...new Set(found)];
}

/**
 * Whether whom a rule in force is about waits for a person: the analysis proposed it and
 * nobody confirmed it. A held-back exclusion carries its scope in its own proposal.
 */
export function scopeWaits(column: ColumnKnowledge): boolean {
  return (
    Boolean(column.excludes_rows_when) &&
    !column.exclusion_scope &&
    Boolean(column.proposed_exclusion_scope)
  );
}

/** Why an exclusion the analysis saw was not applied by itself. */
export function exclusionHeldBack(table: TableKnowledge): string {
  return table.role === 'dimension' || table.role === 'dictionary'
    ? i18n.t('knowledge:heldBack.reference')
    : i18n.t('knowledge:heldBack.tooMany');
}

/** One part of a metric's definition that a proposal changes, in words. */
export type MetricDifference = { what: string; now: string; proposed: string };

/**
 * What a proposal changes, part by part: its label, and the parts a re-analysis compares
 * (how it adds up, over what, under which conditions, by which time, divided by what). A
 * one-line description can read the same for both when only the time basis moved.
 */
export function metricDifferences(
  now: MetricKnowledge,
  proposed: MetricKnowledge,
  table: TableKnowledge | undefined,
  metrics?: MetricKnowledge[],
): MetricDifference[] {
  const none = i18n.t('knowledge:difference.none');
  const column = (name: string | null) => (name ? columnName(table, name) : none);
  const conditions = (m: MetricKnowledge) =>
    m.filters.length
      ? m.filters
          .map(
            (f) =>
              `${columnName(table, f.column)} ${f.op} ${Array.isArray(f.value) ? f.value.join(', ') : f.value}`,
          )
          .join(' · ')
      : none;
  const parts: [string, (m: MetricKnowledge) => string][] = [
    // A label of its own, told apart from a namesake that counts something else in time.
    [i18n.t('knowledge:difference.label'), (m) => m.label],
    [i18n.t('knowledge:difference.aggregation'), (m) => AGGREGATION[m.aggregation]],
    [
      i18n.t('knowledge:difference.target'),
      (m) =>
        m.aggregation === 'count' && !m.target_column
          ? i18n.t('knowledge:difference.rows')
          : column(m.target_column),
    ],
    [i18n.t('knowledge:difference.filters'), conditions],
    [i18n.t('knowledge:difference.time'), (m) => column(m.time_column)],
    [
      i18n.t('knowledge:difference.denominator'),
      (m) => (m.divide_by ? denominatorName(m.divide_by, metrics) : none),
    ],
  ];
  return parts
    .map(([what, show]) => ({ what, now: show(now), proposed: show(proposed) }))
    .filter((d) => d.now !== d.proposed);
}
