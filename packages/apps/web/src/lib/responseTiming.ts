import { authorization } from './api';
import type { components } from './api/schema.gen';

/** Browser display timings only. No text or project/question IDs in measured values.
 * DevTools exposes the latest numeric sample as knoria.response.display.<sample>.
 * Submit samples start before intake; resume samples start when this browser attaches. */
export type ResponseTiming = {
  sample: number;
  origin: 'submit' | 'resume';
  first_feedback_ms: number | null;
  first_result_ms: number | null;
  max_silence_ms: number;
  total_ms: number | null;
  backgrounded: boolean;
};
type Observation = ResponseTiming & {
  started: number;
  changed: number;
  signature: string;
  reported: boolean;
};
const observations = new Map<string, Observation>();
let sequence = 0;
const name = (sample: number) => `knoria.response.display.${sample}`;

export function beginResponseTiming(
  id: string,
  origin: ResponseTiming['origin'],
  started = performance.now(),
) {
  if (observations.has(id)) return;
  observations.set(id, {
    sample: ++sequence,
    origin,
    started,
    changed: started,
    signature: '',
    reported: false,
    first_feedback_ms: null,
    first_result_ms: null,
    max_silence_ms: 0,
    total_ms: null,
    backgrounded: false,
  });
  if (observations.size > 50) {
    const oldest = observations.entries().next().value!;
    performance.clearMeasures?.(name(oldest[1].sample));
    observations.delete(oldest[0]);
  }
}

/** Called only after meaningful content is present in a visible, painted DOM. */
export function recordResponseDisplay(
  id: string,
  signature: string,
  result: boolean,
  finished: boolean,
  now = performance.now(),
): ResponseTiming | undefined {
  const current = observations.get(id);
  if (!current || current.total_ms !== null) return;
  const elapsed = Math.max(0, now - current.started);
  const changed = Boolean(signature && signature !== current.signature);
  if (changed || finished) {
    current.max_silence_ms = Math.max(current.max_silence_ms, now - current.changed);
    current.changed = now;
    current.signature = signature;
  }
  if (changed && current.first_feedback_ms === null) current.first_feedback_ms = elapsed;
  if (result && current.first_result_ms === null) current.first_result_ms = elapsed;
  if (finished) current.total_ms = elapsed;
  const {
    sample,
    origin,
    first_feedback_ms,
    first_result_ms,
    max_silence_ms,
    total_ms,
    backgrounded,
  } = current;
  const detail: ResponseTiming = {
    sample,
    origin,
    first_feedback_ms,
    first_result_ms,
    max_silence_ms,
    total_ms,
    backgrounded,
  };
  if (changed || finished) {
    try {
      performance.clearMeasures(name(sample));
      performance.measure(name(sample), { start: current.started, end: now, detail });
    } catch {
      // Optional diagnostics never affect rendering in older browsers.
    }
  }
  return detail;
}

export function responseBackgrounded(id: string) {
  const current = observations.get(id);
  if (current && current.total_ms === null) current.backgrounded = true;
}

/** One bounded sample after completion. The path authenticates the owner; only fixed
 * numeric measurements and finite categories enter metrics. This deliberately avoids
 * request(): a telemetry 401 must never navigate away from the person's answer.
 * No retries, response text, cookies, question text or DOM digest are transmitted. */
export function reportResponseTiming(id: string, project: string, turn: string): void {
  const current = observations.get(id);
  if (!current || current.total_ms === null || current.reported) return;
  const headers = authorization();
  if (!headers.authorization) return;
  current.reported = true;
  const durations = [
    current.first_feedback_ms,
    current.first_result_ms,
    current.max_silence_ms,
    current.total_ms,
  ];
  if (durations.some((value) => value !== null && (!Number.isFinite(value) || value > 3_600_000)))
    return;
  const rounded = (value: number | null) =>
    value === null ? null : Math.max(0, Math.round(value));
  const body = {
    origin: current.origin,
    first_feedback_ms: rounded(current.first_feedback_ms),
    first_result_ms: rounded(current.first_result_ms),
    max_silence_ms: Math.max(0, Math.round(current.max_silence_ms)),
    total_ms: Math.max(0, Math.round(current.total_ms)),
    backgrounded: current.backgrounded,
  } satisfies components['schemas']['DisplayTiming'];
  try {
    void fetch(
      `/api/projects/${encodeURIComponent(project)}/chat/turns/${encodeURIComponent(turn)}/display-timing`,
      {
        method: 'POST',
        headers: { ...headers, 'content-type': 'application/json' },
        credentials: 'omit',
        body: JSON.stringify(body),
        keepalive: true,
        signal: AbortSignal.timeout(5000),
      },
    ).catch(() => {
      // A lost sample is preferable to retries or UI disruption.
    });
  } catch {
    // Optional telemetry never prevents an answer from rendering.
  }
}
