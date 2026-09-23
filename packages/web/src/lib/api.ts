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

/** FastAPI sends a string, or for validation errors a list of { msg } objects. */
function errorMessage(detail: unknown): string {
  if (typeof detail === 'string') return detail;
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
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(response.status, errorMessage(body?.detail) || response.statusText);
  }
  return response.json() as Promise<T>;
}
