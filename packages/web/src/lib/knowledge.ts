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

export type KnowledgeSnapshot = {
  project_id: string;
  version: number;
  created_at: string;
  tables: TableKnowledge[];
  joins: JoinKnowledge[];
  code_domains: CodeDomain[];
  metrics: MetricKnowledge[];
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

export const knowledgeApi = {
  active: (projectId: string) =>
    request<{ version: KnowledgeVersion; snapshot: KnowledgeSnapshot }>(
      `/projects/${encodeURIComponent(projectId)}/knowledge`,
    ),
};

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
