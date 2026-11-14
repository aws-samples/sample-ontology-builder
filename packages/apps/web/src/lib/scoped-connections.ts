import { request } from './api';
import type { components } from './api/schema.gen';

export type OwnedMcpConnections = components['schemas']['OwnedConnections'];
export type OwnedMcpConnection = components['schemas']['OwnedConnectionOut'];

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/mcp-connections`;

/** The signed-in person's own project-limited MCP connections, and their part of the limit. */
export const scopedConnectionsApi = {
  list: (projectId: string, signal?: AbortSignal) =>
    request<OwnedMcpConnections>(base(projectId), { signal }),
  revoke: (projectId: string, clientId: string) =>
    request<void>(`${base(projectId)}/${encodeURIComponent(clientId)}`, { method: 'DELETE' }),
};
