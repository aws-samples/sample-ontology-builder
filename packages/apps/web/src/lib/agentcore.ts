import { ApiError, authorization, signInAgain } from './api';

// What the knowledge steward (knowledgeChat.ts) and the answerer (answerStream.ts) share:
// both run on Bedrock AgentCore Runtime, reached through CloudFront at /{prefix}/*, and
// stream each event as an SSE `data:` line.

/**
 * Where a runtime's invocations are sent: the deployed runtime by its ARN, through
 * CloudFront; locally the runtime itself (vite's proxy), which serves `/invocations`.
 */
export function invocationsOf(
  prefix: 'steward' | 'answerer' | 'evaluator',
  arn: string | undefined,
): string {
  return arn
    ? `/${prefix}/runtimes/${encodeURIComponent(arn)}/invocations?qualifier=DEFAULT`
    : `/${prefix}/invocations`;
}

/**
 * The AgentCore session a runtime is invoked in. A new session starts a new runtime, which
 * takes a while to wake; one session per browser, runtime and project keeps it warm across
 * conversations (the conversation itself is named in the payload). It must be 33
 * characters or more.
 */
export function runtimeSession(
  prefix: 'steward' | 'answerer' | 'evaluator',
  projectId: string,
): string {
  let browser = localStorage.getItem('knoria-steward-browser');
  if (!browser) {
    browser = crypto.randomUUID();
    localStorage.setItem('knoria-steward-browser', browser);
  }
  return `knoria-${prefix}-${projectId}-${browser}`;
}

/** An event a runtime streams: its type, and an error's status and words. */
export type RuntimeEvent = { type: string; status?: number; message?: string };

/**
 * POST `body` to a runtime and give each event it streams to `onEvent`, as it comes. A line
 * may arrive split across chunks, so only whole lines are read. An error event is thrown
 * as an ApiError; `unreachable` is said when the runtime answers with no stream.
 */
export async function invokeRuntime<E extends RuntimeEvent>(
  url: string,
  session: string,
  body: unknown,
  onEvent: (event: E) => void,
  unreachable: string,
): Promise<void> {
  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
      accept: 'text/event-stream',
      'X-Amzn-Bedrock-AgentCore-Runtime-Session-Id': session,
      ...authorization(),
    },
    body: JSON.stringify(body),
  });
  if (response.status === 401) signInAgain();
  if (!response.ok || !response.body) throw new ApiError(response.status, unreachable);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = '';
  for (;;) {
    const { value, done } = await reader.read();
    rest += value ?? '';
    const lines = rest.split('\n');
    rest = done ? '' : (lines.pop() ?? '');
    for (const raw of lines) {
      const line = raw.startsWith('data:') ? raw.slice(5).trim() : raw.trim();
      if (!line) continue;
      const event = JSON.parse(line) as E;
      if (event.type === 'error') {
        if (event.status === 401) signInAgain();
        throw new ApiError(event.status ?? 500, event.message ?? '');
      }
      onEvent(event);
    }
    if (done) return;
  }
}
