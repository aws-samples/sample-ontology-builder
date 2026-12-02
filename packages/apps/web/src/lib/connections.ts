import { useQuery } from '@tanstack/react-query';
import { ApiError, request } from './api';
import type { components } from './api/schema.gen';
import { keys } from './query-keys';

type Schemas = components['schemas'];

/** A DB Knoria found in the account it is installed in: what a person picks. */
export type FoundDatabase = Schemas['Database'];
export type FoundSecret = Schemas['SecretCandidate'];
export type Engine = FoundDatabase['engine'];
/** A change Knoria makes in the account only once the person agrees to it. */
export type Change = Schemas['Change'];
export type Check = Schemas['core__sources__managed_connection__Check'];
export type ConnectionPlan = Schemas['PlanOut'];
export type ManagedConnection = Schemas['ManagedConnection'];
export type ConnectionStep = Schemas['application__projects__managed_connections__Step'];

/** What the person chose: the DB, its database, the account it is read with, and consents. */
export type Picked = {
  kind: FoundDatabase['kind'];
  identifier: string;
  database: string;
  secret_arn: string;
  new_secret: { username: string; password: string } | null;
  consents: Change[];
};

const base = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/connections`;

export const connectionsApi = {
  /** Owners over all the data only; 404 when this install does not make connections. */
  discover: (projectId: string) =>
    request<{ databases: FoundDatabase[] }>(`${base(projectId)}/discover`),
  plan: (projectId: string, picked: Picked) =>
    request<ConnectionPlan>(`${base(projectId)}/plan`, {
      method: 'POST',
      body: JSON.stringify(picked),
    }),
  /** Started without waiting: the record is followed with `get`. */
  start: (projectId: string, picked: Picked) =>
    request<ManagedConnection>(base(projectId), {
      method: 'POST',
      body: JSON.stringify(picked),
    }),
  list: (projectId: string) => request<ManagedConnection[]>(base(projectId)),
  get: (projectId: string, connectionId: string) =>
    request<ManagedConnection>(`${base(projectId)}/${encodeURIComponent(connectionId)}`),
  /** One never saved as a source: what it made is removed, then its record. */
  remove: (projectId: string, connectionId: string) =>
    request<void>(`${base(projectId)}/${encodeURIComponent(connectionId)}`, { method: 'DELETE' }),
};

/** The same change as the server compares them (connection_service._same). */
export function changeKey(change: Change): string {
  return [change.kind, change.target, change.service, change.port ?? ''].join('|');
}

/** A refusal's code, when the server gave one ({detail: {code}}). */
export function refusalCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined;
  const detail = error.detail as { code?: unknown } | undefined;
  return typeof detail?.code === 'string' ? detail.code : undefined;
}

/** Discovery is offered here: false when the install does not make connections (404) or
 * the person may not have them made (403); then only the hand-made path is shown. */
export function discoveryOffered(error: unknown): boolean {
  return !(error instanceof ApiError && (error.status === 404 || error.status === 403));
}

/** The DBs of the account; a refusal (403, 404) is not asked again. */
export function useDiscoveredDatabases(projectId: string, enabled: boolean) {
  return useQuery({
    queryKey: keys.connectionDiscovery(projectId),
    queryFn: () => connectionsApi.discover(projectId),
    enabled,
    staleTime: 60_000,
    retry: (failures, error) => !(error instanceof ApiError && error.status < 500) && failures < 2,
  });
}

/** The region a connection is in, from its subnet's availability zone (ap-northeast-2a). */
export function regionOf(availabilityZone: string): string {
  return /^[a-z]{2}(?:-[a-z]+)+-\d+/.exec(availabilityZone)?.[0] ?? 'ap-northeast-2';
}

/** Whether a connection is still changing: followed until it settles. */
export function settling(connection: ManagedConnection | undefined): boolean {
  return connection?.status === 'provisioning' || connection?.status === 'deleting';
}

/**
 * The SQL that makes a read-only DB user, for the person to run as the DB's admin. The
 * password is a placeholder: what they type is never written back on the screen.
 */
export function readOnlyUserSql(engine: Engine, user: string, database: string): string {
  const name = user.trim() || 'knoria_reader';
  const db = database.trim() || '<database>';
  switch (engine) {
    case 'postgresql':
      return [
        `CREATE USER ${name} WITH PASSWORD '<password>';`,
        `GRANT CONNECT ON DATABASE ${db} TO ${name};`,
        `GRANT USAGE ON SCHEMA public TO ${name};`,
        `GRANT SELECT ON ALL TABLES IN SCHEMA public TO ${name};`,
        `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO ${name};`,
      ].join('\n');
    case 'redshift':
      return [
        `CREATE USER ${name} PASSWORD '<password>';`,
        `GRANT USAGE ON SCHEMA public TO ${name};`,
        `GRANT SELECT ON ALL TABLES IN SCHEMA public TO ${name};`,
        `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO ${name};`,
      ].join('\n');
    case 'mysql':
      return [
        `CREATE USER '${name}'@'%' IDENTIFIED BY '<password>';`,
        `GRANT SELECT, SHOW VIEW ON ${db}.* TO '${name}'@'%';`,
      ].join('\n');
    case 'sqlserver':
      return [
        `CREATE LOGIN ${name} WITH PASSWORD = '<password>';`,
        `USE ${db};`,
        `CREATE USER ${name} FOR LOGIN ${name};`,
        `ALTER ROLE db_datareader ADD MEMBER ${name};`,
      ].join('\n');
  }
}
