import type { TFunction } from 'i18next';
import type { Change, Check, ManagedConnection } from '../../../lib/connections';

type T = TFunction<'connections'>;

const SERVICES = ['secretsmanager', 's3', 'glue'] as const;
type Service = (typeof SERVICES)[number];

function serviceName(t: T, service: string): string {
  return (SERVICES as readonly string[]).includes(service)
    ? t(`service.${service as Service}`)
    : service;
}

const text = (value: unknown): string =>
  value === undefined || value === null ? '' : String(value);

/** What one row of the checklist says: how it holds, or what is missing. */
export function sayCheck(t: T, check: Check): string {
  const { code, reason } = check;
  if (code === 'db_port' && (reason === 'admitted' || reason === 'not_admitted')) {
    return t(`review.check.db_port.${reason}`);
  }
  if (
    code.startsWith('reach.') &&
    (reason === 'nat' ||
      reason === 'endpoint' ||
      reason === 'no_endpoint' ||
      reason === 'endpoint_closed')
  ) {
    return t(`review.check.reach.${reason}`, { service: serviceName(t, code.slice(6)) });
  }
  if (code === 'secret' && (reason === 'own' || reason === 'read_consent' || reason === 'none')) {
    return t(`review.check.secret.${reason}`);
  }
  return t('review.check.other', { reason: `${code} ${reason}`.trim() });
}

/** The exact change Knoria would make, as the person agrees to it. */
export function sayChange(t: T, change: Change): string {
  const detail = change.detail;
  switch (change.kind) {
    case 'db_rule':
    case 'endpoint_rule':
      return t('review.change.rule', {
        target: change.target,
        port: text(detail.port ?? change.port),
        from: text(detail.from_group),
      });
    case 'endpoint':
      return detail.type === 'Gateway'
        ? t('review.change.gateway', {
            target: change.target,
            routeTable: text(detail.route_table),
          })
        : t('review.change.interface', {
            target: change.target,
            service: serviceName(t, change.service),
            subnet: text(detail.subnet),
          });
    case 'secret_read':
      return t('review.change.secret', { target: change.target });
  }
}

/** The cost a change brings, when it brings one worth saying before agreeing. */
export function sayCost(t: T, change: Change): string | undefined {
  if (change.kind !== 'endpoint') return undefined;
  return change.detail.type === 'Gateway' ? t('review.cost.gateway') : t('review.cost.interface');
}

const ERRORS = [
  'access_denied',
  'limit',
  'endpoint_failed',
  'endpoint_timeout',
  'catalog_failed',
  'catalog_timeout',
  'unreachable_db',
  'in_use',
  'catalog_delete_failed',
  'catalog_delete_timeout',
] as const;
type ErrorCode = (typeof ERRORS)[number];

/** The code a connection failed with: its last part (`catalog:catalog_timeout`,
 * `remove:security_group:in_use`), as a step records it. */
export function errorCode(connection: ManagedConnection): string {
  const failed = connection.steps?.find((step) => step.status === 'failed' && step.error);
  const raw = failed?.error || connection.error;
  return raw.split(':').pop() ?? '';
}

/** A failure in plain words; the raw code is shown only under "details". */
export function sayError(t: T, code: string): string {
  return (ERRORS as readonly string[]).includes(code)
    ? t(`progress.error.${code as ErrorCode}`)
    : t('progress.error.unknown');
}
