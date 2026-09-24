import { request } from './api';

export type ColumnRole =
  'identifier' | 'code' | 'dimension' | 'time' | 'measure' | 'attribute' | 'other';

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
  aggregation: 'sum' | 'avg' | 'min' | 'max' | 'count' | 'count_distinct';
  target_column: string | null;
  filters: MetricFilter[];
  time_column: string | null;
  unknowns: string[];
  status: 'valid' | 'invalid';
  problems: string[];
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
    }
  | { kind: 'exclusion.set'; table: string; column: string; value: string | null }
  | { kind: 'exclusion.reject'; table: string; column: string }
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
      clear_target?: boolean;
      clear_time?: boolean;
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
};

const project = (projectId: string) => `/projects/${encodeURIComponent(projectId)}`;

export const knowledgeApi = {
  active: (projectId: string) =>
    request<{ version: KnowledgeVersion; snapshot: KnowledgeSnapshot }>(
      `${project(projectId)}/knowledge`,
    ),
  versions: (projectId: string) =>
    request<{ versions: KnowledgeVersion[] }>(`${project(projectId)}/knowledge/versions`),
  changes: (projectId: string) =>
    request<{ changes: ChangeSet[] }>(`${project(projectId)}/knowledge/changes`),
  propose: (projectId: string, body: { title: string; changes: Change[]; apply: boolean }) =>
    request<ChangeSet>(`${project(projectId)}/knowledge/changes`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  applyChange: (projectId: string, id: string) =>
    request<ChangeSet>(`${project(projectId)}/knowledge/changes/${encodeURIComponent(id)}/apply`, {
      method: 'POST',
    }),
  /** Several pending change sets as one new version. */
  applyTogether: (projectId: string, ids: string[]) =>
    request<{ changes: ChangeSet[] }>(`${project(projectId)}/knowledge/changes/apply`, {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),
  discardChange: (projectId: string, id: string) =>
    request<ChangeSet>(
      `${project(projectId)}/knowledge/changes/${encodeURIComponent(id)}/discard`,
      { method: 'POST' },
    ),
};

/** A change in words, for the review before it is applied. */
export function describeChange(change: Change, snapshot: KnowledgeSnapshot): string {
  const table = (id: string) => {
    const found = snapshot.tables.find((t) => t.id === id);
    return found ? tableTitle(found) : id;
  };
  const metric = (id: string) => snapshot.metrics.find((m) => m.id === id)?.label ?? id;
  const concept = (name: string) => snapshot.concepts?.find((c) => c.name === name)?.label ?? name;
  switch (change.kind) {
    case 'table.update':
      return `${table(change.table)}: ${[
        change.label && `이름 → ${change.label}`,
        change.description !== undefined && '설명 수정',
      ]
        .filter(Boolean)
        .join(', ')}`;
    case 'column.update':
      return `${table(change.table)}.${change.column}: ${[
        change.label && `이름 → ${change.label}`,
        change.description !== undefined && '설명 수정',
        change.synonyms && `동의어 ${change.synonyms.join(', ') || '없음'}`,
      ]
        .filter(Boolean)
        .join(', ')}`;
    case 'exclusion.set':
      return change.value === null
        ? `${table(change.table)}: ${change.column} 제외 규칙 해제`
        : `${table(change.table)}: ${change.column} = ${change.value}인 행을 모든 집계에서 뺌`;
    case 'exclusion.reject':
      return `${table(change.table)}: ${change.column} 제외 제안 거절`;
    case 'metric.update': {
      // What it changes, in the metric's own terms: a proposal is read before it is accepted.
      const found = snapshot.metrics.find((m) => m.id === change.metric);
      const on = snapshot.tables.find((t) => t.id === found?.table);
      const parts = [
        change.label && `이름 → ${change.label}`,
        change.aggregation && `계산 → ${AGGREGATION[change.aggregation]}`,
        change.target_column && `대상 → ${columnName(on, change.target_column)}`,
        change.filters &&
          `조건 → ${
            change.filters
              .map(
                (f) =>
                  `${columnName(on, f.column)} ${f.op} ${Array.isArray(f.value) ? f.value.join(', ') : f.value}`,
              )
              .join(' · ') || '없음'
          }`,
        change.time_column && `시간 기준 → ${columnName(on, change.time_column)}`,
        change.synonyms && `다른 이름 → ${change.synonyms.join(', ')}`,
        change.description && '설명 수정',
      ].filter(Boolean);
      return `지표 ${metric(change.metric)}: ${parts.join(' · ') || '수정'}`;
    }
    case 'metric.add':
      return `지표 추가: ${change.definition.label} (${table(change.table)})`;
    case 'metric.remove':
      return `지표 삭제: ${metric(change.metric)}`;
    case 'proposal.accept':
      return `지표 ${metric(change.metric)}: 재분석이 제안한 정의로 바꿈`;
    case 'proposal.reject':
      return `지표 ${metric(change.metric)}: 재분석 제안 거절`;
    case 'term.add':
      return `용어 ${change.term.term}: ${change.term.meaning}`;
    case 'term.update':
      return `용어 ${change.term} 수정`;
    case 'term.remove':
      return `용어 ${change.term} 삭제`;
    case 'join.remove':
      return `조인 삭제: ${change.join}`;
    case 'concept.update':
      return `개념 ${concept(change.concept)} 수정`;
    case 'concept.add':
      return `개념 추가: ${change.label}${change.description ? ` — ${change.description}` : ''}`;
    case 'relation_type.add':
      return `관계 종류 추가: ${concept(change.relation.domain)} —${change.relation.label}→ ${concept(change.relation.range)}`;
    case 'relation_type.remove':
      return `관계 종류 삭제: ${snapshot.relation_types?.find((r) => r.name === change.name)?.label ?? change.name}`;
    case 'concept.remove':
      return `개념 삭제: ${concept(change.concept)}`;
    case 'concept.merge':
      return `개념 합치기: ${concept(change.concept)} → ${concept(change.into)}`;
    case 'concept.bind':
      return `${table(change.table)}.${change.columns.join('+')} → 개념 ${concept(change.concept)}`;
    case 'concept.unbind':
      return `${table(change.table)}.${change.columns.join('+')} ↛ 개념 ${concept(change.concept)}`;
  }
}

export const TABLE_ROLE: Record<TableKnowledge['role'], string> = {
  event: '사건',
  snapshot: '일별 상태',
  dimension: '기준정보',
  dictionary: '코드 사전',
  other: '기타',
};

export const COLUMN_ROLE: Record<ColumnRole, string> = {
  time: '시간',
  identifier: '식별자',
  code: '코드',
  dimension: '구분',
  measure: '측정값',
  attribute: '속성',
  other: '기타',
};

export const AGGREGATION: Record<MetricKnowledge['aggregation'], string> = {
  sum: '합계',
  avg: '평균',
  min: '최솟값',
  max: '최댓값',
  count: '행 수',
  count_distinct: '고유 개수',
};

/** "결제금액 합계 · 제외유저여부 = N" — a metric's definition in words. */
export function describeMetric(metric: MetricKnowledge, table: TableKnowledge | undefined): string {
  const label = (name: string) => table?.columns.find((c) => c.name === name)?.label || name;
  const what =
    metric.aggregation === 'count' && !metric.target_column
      ? '행 수'
      : `${label(metric.target_column ?? '')} ${AGGREGATION[metric.aggregation]}`;
  const filters = metric.filters.map(
    (f) => `${label(f.column)} ${f.op} ${Array.isArray(f.value) ? f.value.join(', ') : f.value}`,
  );
  return [what, ...filters].join(' · ');
}

/**
 * A table's name for a card or a heading. Labels the model wrote sometimes run on into
 * a description ("game_02 공통캐릭터마스터 - 캐릭터 생성일, ..."); the title is the part before.
 */
export function tableTitle(table: TableKnowledge): string {
  const label = (table.label || table.name).split(/\s[-—–:]\s|,\s|\.\s/)[0].trim();
  return label.replace(/ ?테이블(로)?$/, '') || table.name;
}

/** "제외유저여부(col_07)" — a column as people read it, with the name it has. */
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
  | { kind: 'exclusion'; table: TableKnowledge; column: ColumnKnowledge };

/** The analysis run a proposal names; older snapshots did not record it. */
export function proposedBy(proposal: Proposal): string | null {
  return (
    (proposal.kind === 'metric'
      ? proposal.metric.proposed_by
      : proposal.column.proposed_exclusion_by) ?? null
  );
}

export function proposalsOf(tables: TableKnowledge[], metrics: MetricKnowledge[]): Proposal[] {
  const byId = new Map(tables.map((t) => [t.id, t]));
  return [
    ...metrics
      .filter((m) => m.proposed)
      .map((metric) => ({ kind: 'metric' as const, table: byId.get(metric.table), metric })),
    ...tables.flatMap((table) =>
      table.columns
        .filter((c) => Boolean(c.proposed_exclusion))
        .map((column) => ({ kind: 'exclusion' as const, table, column })),
    ),
  ];
}

/** Why an exclusion the analysis saw was not applied by itself. */
export function exclusionHeldBack(table: TableKnowledge): string {
  return table.role === 'dimension' || table.role === 'dictionary'
    ? '기준정보 표는 이름을 주는 표라 행을 빼지 않습니다.'
    : '예외 표시라 하기엔 해당 행이 많습니다.';
}

/** One part of a metric's definition that a proposal changes, in words. */
export type MetricDifference = { what: string; now: string; proposed: string };

/**
 * What a proposal changes, part by part: the parts a re-analysis compares (how it adds
 * up, over what, under which conditions, by which time). A one-line description can read
 * the same for both when only the time basis moved.
 */
export function metricDifferences(
  now: MetricKnowledge,
  proposed: MetricKnowledge,
  table: TableKnowledge | undefined,
): MetricDifference[] {
  const column = (name: string | null) => (name ? columnName(table, name) : '없음');
  const conditions = (m: MetricKnowledge) =>
    m.filters.length
      ? m.filters
          .map(
            (f) =>
              `${columnName(table, f.column)} ${f.op} ${Array.isArray(f.value) ? f.value.join(', ') : f.value}`,
          )
          .join(' · ')
      : '없음';
  const parts: [string, (m: MetricKnowledge) => string][] = [
    ['계산', (m) => AGGREGATION[m.aggregation]],
    [
      '대상',
      (m) => (m.aggregation === 'count' && !m.target_column ? '행' : column(m.target_column)),
    ],
    ['조건', conditions],
    ['시간 기준', (m) => column(m.time_column)],
  ];
  return parts
    .map(([what, show]) => ({ what, now: show(now), proposed: show(proposed) }))
    .filter((d) => d.now !== d.proposed);
}
