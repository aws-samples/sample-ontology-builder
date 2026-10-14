import i18n from '../i18n';

// A metric's problem the API writes as a code, "verify.unverified: <the engine's
// reason>" (core/knowledge/verify.py): said in the reader's language. Any other
// problem is the check's own words.
const UNVERIFIED = 'verify.unverified: ';

export function metricProblem(problem: string): string {
  const missingDenominator = 'knowledge.missing_denominator: ';
  if (problem.startsWith(missingDenominator)) return problem.slice(missingDenominator.length);
  return problem.startsWith(UNVERIFIED)
    ? i18n.t('sources:table.problem.unverified', { reason: problem.slice(UNVERIFIED.length) })
    : problem;
}
