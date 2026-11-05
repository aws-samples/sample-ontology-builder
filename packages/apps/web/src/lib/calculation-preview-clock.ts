import type { Question } from './questions';

// One deadline per immutable certificate for this page's lifetime. Keeping expired
// entries prevents an old stream replay from starting the same lifetime again.
const deadlines = new Map<string, number>();

function certificate(question: Question): string | undefined {
  const preview = question.calculation_preview;
  if (!preview) return undefined;
  return JSON.stringify([
    question.conversation_id,
    question.id,
    preview.id,
    preview.revision,
    preview.created_at,
    preview.expires_at,
  ]);
}

/** Observe at REST/stream ingress, before caching or attaching another observer.
 * A fresh server projection can shorten a deadline, never restart it. Old payloads
 * without a server observation cannot establish a safe client-side lifetime. */
export function observeCalculationPreview(question: Question, now = performance.now()): void {
  const preview = question.calculation_preview;
  const key = certificate(question);
  if (!preview || !key || !Number.isFinite(now)) return;
  const observed = Date.parse(preview.observed_at ?? '');
  const expires = Date.parse(preview.expires_at);
  const created = Date.parse(preview.created_at);
  if (![observed, expires, created].every(Number.isFinite) || observed < created) return;
  const deadline = now + Math.max(0, expires - observed);
  deadlines.set(key, Math.min(deadlines.get(key) ?? deadline, deadline));
}

/** Read-only: rendering or replaying a cached object cannot refresh its deadline. */
export function calculationPreviewAlive(question: Question, now: number): boolean {
  const key = certificate(question);
  const deadline = key ? deadlines.get(key) : undefined;
  return deadline !== undefined && Number.isFinite(now) && now < deadline;
}
