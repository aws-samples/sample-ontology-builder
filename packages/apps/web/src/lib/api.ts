import i18n from '../i18n';
import { jobError } from './jobs';

export class ApiError extends Error {
  /** The server's `detail` as sent, for a screen that reads its structured fields. */
  declare readonly detail?: unknown;

  constructor(
    readonly status: number,
    message: string,
    detail?: unknown,
  ) {
    super(message);
    // Not enumerable: an error is still equal to one made from its status and message.
    Object.defineProperty(this, 'detail', { value: detail });
    // Keep the server's structured response so an already displayed error follows a
    // language change, just as a stored job error does.
    if (detail !== undefined) {
      Object.defineProperty(this, 'message', {
        configurable: true,
        get: () => errorMessage(detail) || message,
      });
    }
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
  if (typeof detail === 'string') return jobError(detail);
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
    return typeof message === 'string' ? jobError(message) : '';
  }
  if (Array.isArray(detail)) {
    return detail
      .map((item) => jobError(String(item?.msg ?? '').replace(/^Value error, /, '')))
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
    throw new ApiError(
      response.status,
      errorMessage(body?.detail) || response.statusText,
      body?.detail,
    );
  }
  // A response with no body (204 No Content, a delete) is a success with nothing to read.
  if (response.status === 204 || response.status === 205) return undefined as T;
  return response.json() as Promise<T>;
}

/** A response that is text, not JSON (a Turtle file), read as `request` reads JSON. */
export async function requestText(path: string): Promise<string> {
  const token = accessToken();
  const response = await fetch(`/api${path}`, {
    headers: token ? { authorization: `Bearer ${token}` } : {},
  });
  if (response.status === 401) signInAgain();
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      errorMessage(body?.detail) || response.statusText,
      body?.detail,
    );
  }
  return response.text();
}

/**
 * A page of a value too large for one response (knoria_api.knowledge KnowledgePage, as
 * mcp_contract.data.page makes it): the whole value as `data`, or `chunk` (base64) of its
 * JSON's bytes from `offset`, of the value whose bytes' digest is `revision`.
 */
type Page<T> = {
  revision: string;
  total_bytes: number;
  offset: number;
  next_offset: number | null;
  encoding: 'json' | 'base64-json' | 'base64-gzip-json';
  data?: T | null;
  chunk?: string | null;
  decoded_bytes?: number | null;
};

const incomplete = () => new ApiError(502, i18n.t('common:refused.incomplete'));

async function readPages<T>(path: string, compressed: boolean, signal?: AbortSignal): Promise<T> {
  signal?.throwIfAborted();
  const init: RequestInit = {
    signal,
    ...(compressed && typeof DecompressionStream !== 'undefined'
      ? { headers: { accept: 'application/vnd.knoria.knowledge.gzip+json' } }
      : {}),
  };
  const first = await request<Page<T>>(path, init);
  signal?.throwIfAborted();
  if (first.encoding === 'json') return first.data as T;
  // Every page but the last is as long as the first: the rest are asked for at once.
  const size = first.next_offset ?? first.total_bytes;
  const offsets: number[] = [];
  for (let at = size; at < first.total_bytes; at += size) offsets.push(at);
  const join = path.includes('?') ? '&' : '?';
  const pinned = (at: number) =>
    `${path}${join}offset=${at}&revision=${encodeURIComponent(first.revision)}`;
  const pages = [
    first,
    ...(await Promise.all(offsets.map((at) => request<Page<T>>(pinned(at), init)))),
  ];
  signal?.throwIfAborted();
  const bytes = new Uint8Array(first.total_bytes);
  let filled = 0;
  for (const [i, page] of pages.entries()) {
    const last = i === pages.length - 1;
    if (
      page.revision !== first.revision ||
      page.encoding !== first.encoding ||
      page.offset !== filled ||
      !page.chunk
    ) {
      throw incomplete();
    }
    const chunk = atob(page.chunk);
    if (filled + chunk.length > bytes.length) throw incomplete();
    // Copy directly: a per-byte Uint8Array.from callback blocks the main thread
    // for large knowledge pages and creates another full-size intermediate array.
    for (let index = 0; index < chunk.length; index++) {
      bytes[filled + index] = chunk.charCodeAt(index);
    }
    filled += chunk.length;
    if ((page.next_offset === null) !== last || (!last && page.next_offset !== filled)) {
      throw incomplete();
    }
  }
  if (filled !== first.total_bytes) throw incomplete();
  if (first.encoding === 'base64-gzip-json') {
    if (!Number.isSafeInteger(first.decoded_bytes) || first.decoded_bytes! <= 0) throw incomplete();
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
    const reader = stream.getReader();
    const chunks: Uint8Array[] = [];
    let length = 0;
    const abort = () => void reader.cancel(signal?.reason).catch(() => {});
    signal?.addEventListener('abort', abort, { once: true });
    try {
      signal?.throwIfAborted();
      for (;;) {
        const next = await reader.read();
        signal?.throwIfAborted();
        if (next.done) break;
        length += next.value.byteLength;
        if (length > first.decoded_bytes!) {
          await reader.cancel();
          throw incomplete();
        }
        chunks.push(next.value);
      }
    } finally {
      signal?.removeEventListener('abort', abort);
      reader.releaseLock();
    }
    if (length !== first.decoded_bytes) throw incomplete();
    const decoded = new Uint8Array(length);
    let offset = 0;
    for (const chunk of chunks) {
      decoded.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return JSON.parse(new TextDecoder().decode(decoded)) as T;
  }
  return JSON.parse(new TextDecoder().decode(bytes)) as T;
}

/**
 * GET a value that may be larger than one response carries, a page at a time. A page of a
 * value changed since the first (a new version, a scope changed) is refused (409): it is
 * read again from the start, as the MCP client does (mcp_contract.client).
 */
export async function requestPaged<T>(
  path: string,
  compressed = false,
  signal?: AbortSignal,
): Promise<T> {
  for (let attempt = 1; ; attempt++) {
    try {
      return await readPages<T>(path, compressed, signal);
    } catch (error) {
      signal?.throwIfAborted();
      if (!(error instanceof ApiError && error.status === 409) || attempt === 3) throw error;
    }
  }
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
