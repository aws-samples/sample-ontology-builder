import { ApiError } from './api';

/** A transient failure may retain a read; a withdrawn permission or resource may not. */
export function isAccessError(error: unknown): error is ApiError {
  return error instanceof ApiError && [401, 403, 404].includes(error.status);
}
