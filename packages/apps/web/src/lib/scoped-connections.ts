import { request } from './api';
import type { components } from './api/schema.gen';

export type OwnedMcpConnections = components['schemas']['OwnedConnections'];
export type OwnedMcpConnection = components['schemas']['OwnedConnectionOut'];

const base = '/me/mcp-connections';

/** The signed-in person's own project-limited MCP connections, and their part of the limit. */
export const scopedConnectionsApi = {
  list: (signal?: AbortSignal) => request<OwnedMcpConnections>(base, { signal }),
  revoke: (connectionId: string) =>
    request<void>(`${base}/${encodeURIComponent(connectionId)}`, { method: 'DELETE' }),
  revokeAll: () => request<void>(base, { method: 'DELETE' }),
};
