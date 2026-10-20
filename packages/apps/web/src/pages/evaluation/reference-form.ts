import type { EvaluationCheck, ReferenceInput } from '../../lib/evaluations';

export const CHECK_KINDS: EvaluationCheck['kind'][] = [
  'status',
  'rubric',
  'number',
  'sql_result',
  'contains',
  'not_contains',
  'row_count',
  'semantic',
  'latency',
  'scan_bytes',
];
export const PRIMARY_KINDS = ['status', 'rubric', 'number', 'sql_result'] as const;
export const NUMERIC_KINDS = ['number', 'row_count', 'latency', 'scan_bytes'];
const POSITIVE_KINDS: EvaluationCheck['kind'][] = [
  'contains',
  'number',
  'row_count',
  'sql_result',
  'rubric',
  'semantic',
];

export const hasRequiredExpectation = (checks: EvaluationCheck[]) =>
  checks.some((check) => check.required && POSITIVE_KINDS.includes(check.kind));

export function newCheck(kind: EvaluationCheck['kind']): EvaluationCheck {
  return {
    kind,
    value: kind === 'status' ? 'answered' : '',
    required: true,
    column: '',
    tolerance: 0,
    threshold: 0.8,
    ordered: null,
    minimum: null,
    maximum: null,
  };
}

/** Find incomplete collapsed criteria before sending, so the relevant input can open. */
export function checkReady(check: EvaluationCheck): boolean {
  if (NUMERIC_KINDS.includes(check.kind)) {
    const bounds = [check.minimum, check.maximum].filter((v) => v != null);
    if (!bounds.length || !bounds.every(Number.isFinite)) return false;
    if (check.minimum != null && check.maximum != null && check.minimum > check.maximum)
      return false;
    if (!Number.isFinite(check.tolerance) || check.tolerance < 0) return false;
  } else if (!check.value.trim()) return false;
  if (check.kind === 'rubric' || check.kind === 'semantic')
    return Number.isFinite(check.threshold) && check.threshold >= 0 && check.threshold <= 1;
  return true;
}

export function referenceForSave(draft: ReferenceInput): ReferenceInput {
  const question = draft.question.trim();
  return {
    ...draft,
    question,
    title: draft.title.trim() || question.slice(0, 160),
    suite: draft.suite?.trim() || 'default',
    tables: draft.tables?.filter(Boolean),
    knowledge_refs: draft.knowledge_refs?.filter(Boolean),
    replies: draft.replies?.filter((r) => r.trim()),
    accepts_clarification: draft.accepts_clarification?.map((c) => c.trim()).filter(Boolean),
  };
}
