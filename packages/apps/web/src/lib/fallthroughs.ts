import { request } from './api';
import type { Fallthrough } from './questions';

/** Questions the QuerySpec passed on, gathered by why: what it should learn next. */
export type PassedOnGroup = {
  /** The shape's name when the spec could not say the question; '' for other kinds. */
  name: string;
  kind: Fallthrough['kind'];
  count: number;
  /** The later path that answered them: ontop, direct, or '' for none. */
  answered_by: Record<string, number>;
  examples: {
    question_id: string;
    question: string;
    asked_at: string;
    engine: string;
    reason: string;
  }[];
};

export type PassedOnReport = { asked: number; passed_on: number; groups: PassedOnGroup[] };

export const fallthroughsApi = {
  /** `merge`: shape names that mean one shape gathered by the model (one model call). */
  report: (projectId: string, merge = false, signal?: AbortSignal) =>
    request<PassedOnReport>(
      `/projects/${encodeURIComponent(projectId)}/fallthroughs${merge ? '?merge=true' : ''}`,
      { signal },
    ),
};
