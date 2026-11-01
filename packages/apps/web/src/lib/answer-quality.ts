import type { Answer, Fallthrough } from './questions';

/** A doubt about the returned result, not an earlier path or a repaired query. */
export function currentAnswerDoubt(answer: Answer): Fallthrough | undefined {
  const engine = answer.engine ?? 'queryspec';
  const sql = answer.sql?.trim();
  return answer.fallthrough?.find((attempt) => {
    if (attempt.kind !== 'doubted' || attempt.engine !== engine) return false;
    const attemptedSql = attempt.sql?.trim();
    return !sql || !attemptedSql || attemptedSql === sql;
  });
}

export type AnswerOutcome = 'unconfirmed' | 'empty' | 'answered';

/** Presentation only: execution status and the saved answer remain unchanged. */
export function outcomeOfAnswer(answer: Answer): AnswerOutcome {
  if (answer.refusal?.code === 'review.unresolved_empty' || currentAnswerDoubt(answer))
    return 'unconfirmed';
  // Missing legacy metadata cannot establish a zero-row result. A scalar zero
  // (or NULL) still occupies a row and is not an empty result set.
  return Array.isArray(answer.rows) && answer.rows.length === 0 ? 'empty' : 'answered';
}
