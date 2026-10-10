import i18n from '../i18n';

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

let accessToken: () => string | undefined = () => undefined;

/** The auth boundary registers how to read the current access token. */
export function setAccessTokenSource(source: () => string | undefined) {
  accessToken = source;
}

let unauthorized: () => void = () => {};

/**
 * The auth boundary registers what a refused sign-in leads to: signing in again, back to
 * the same address. A 401 means the session ended (expired, revoked), never "empty".
 */
export function setUnauthorizedHandler(handler: () => void) {
  unauthorized = handler;
}

/** A call outside `request` refused for its sign-in leads where a request's would. */
export function signInAgain() {
  unauthorized();
}

/** The signed-in person's authorization, for calls that do not go through `request`. */
export function authorization(): Record<string, string> {
  const token = accessToken();
  return token ? { authorization: `Bearer ${token}` } : {};
}

// Refusals the API gives a code, said in the reader's language; with any other code, its
// own message is said.
const CODED: Record<
  string,
  'baseMoved' | 'impactStale' | 'editInvalid' | 'verifyRetry' | 'verifyTooMany'
> = {
  'knowledge.base_moved': 'baseMoved',
  'knowledge.impact_stale': 'impactStale',
  'knowledge.edit_invalid': 'editInvalid',
  'knowledge.verify_retry': 'verifyRetry',
  'knowledge.verify_too_many': 'verifyTooMany',
};

/**
 * FastAPI sends a string, a list of { msg } objects for validation errors, or for a coded
 * refusal an object { code, message, … }.
 */
export function errorMessage(detail: unknown): string {
  if (typeof detail === 'string') return detail;
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const { code, message, base_version, active_version, metrics, most } = detail as {
      code?: string;
      message?: string;
      base_version?: number;
      active_version?: number;
      metrics?: number | Record<string, string[]>;
      most?: number;
    };
    const known = code ? CODED[code] : undefined;
    if (known) {
      return i18n.t(`common:refused.${known}`, {
        base_version: base_version ?? '?',
        active_version: active_version ?? '?',
        // An edit's metrics that do not compute, each with its problems as the engine said them.
        problems:
          metrics && typeof metrics === 'object'
            ? Object.entries(metrics)
                .map(([metric, problems]) => `${metric}: ${problems.join(', ')}`)
                .join('; ')
            : '',
        edited: typeof metrics === 'number' ? metrics : '?',
        most: most ?? '?',
      });
    }
    return typeof message === 'string' ? message : '';
  }
  if (Array.isArray(detail)) {
    return detail
      .map((item) => String(item?.msg ?? '').replace(/^Value error, /, ''))
      .filter(Boolean)
      .join(' ');
  }
  return '';
}

/** All requests go through `/api`: proxied locally, routed by CloudFront when deployed. */
export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = accessToken();
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: {
      'content-type': 'application/json',
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      ...init?.headers,
    },
  });
  if (response.status === 401) signInAgain();
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(response.status, errorMessage(body?.detail) || response.statusText);
  }
  // A response with no body (204 No Content, a delete) is a success with nothing to read.
  if (response.status === 204 || response.status === 205) return undefined as T;
  return response.json() as Promise<T>;
}

/**
 * PUT a file to a presigned URL, with progress; fetch cannot report upload progress.
 * A URL signed for a content type needs that type sent back.
 */
export function putFile(
  url: string,
  file: File,
  onProgress: (fraction: number) => void,
  contentType?: string,
  signal?: AbortSignal,
): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const xhr = new XMLHttpRequest();
    const aborted = () => {
      xhr.abort();
      reject(new DOMException('Aborted', 'AbortError'));
    };
    const clear = () => signal?.removeEventListener('abort', aborted);
    signal?.addEventListener('abort', aborted, { once: true });
    xhr.open('PUT', url);
    if (contentType) xhr.setRequestHeader('content-type', contentType);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    xhr.onload = () => {
      clear();
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else reject(new Error(i18n.t('common:upload.failed', { status: xhr.status })));
    };
    xhr.onerror = () => {
      clear();
      reject(new Error(i18n.t('common:upload.disconnected')));
    };
    xhr.onabort = () => {
      clear();
      reject(new DOMException('Aborted', 'AbortError'));
    };
    xhr.send(file);
  });
}
