import { useQuery } from '@tanstack/react-query';
import { Database, LoaderCircle, RotateCw, Server } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../../components/Button';
import {
  connectionsApi,
  useDiscoveredDatabases,
  type FoundDatabase,
  type ManagedConnection,
} from '../../../lib/connections';
import { keys } from '../../../lib/query-keys';

/** A connection begun and not saved as a source: the person can take it up again. */
const UNFINISHED = new Set<ManagedConnection['status']>(['provisioning', 'ready', 'failed']);

/** The DBs Knoria found in the account, as cards; the hand-made path below them. */
export function DatabaseChoice({
  projectId,
  onPick,
  onResume,
  onManual,
}: {
  projectId: string;
  onPick: (db: FoundDatabase) => void;
  onResume: (connection: ManagedConnection) => void;
  onManual: () => void;
}) {
  const { t } = useTranslation('connections');
  const discovered = useDiscoveredDatabases(projectId, true);
  const begun = useQuery({
    queryKey: keys.connections(projectId),
    queryFn: () => connectionsApi.list(projectId),
    // Only where this install makes connections.
    enabled: discovered.isSuccess,
    select: (all) => all.filter((c) => !c.source_id && UNFINISHED.has(c.status)),
  });
  const databases = discovered.data?.databases;

  return (
    <div className="managed-step">
      <div className="managed-heading">
        <h3>{t('pick.title')}</h3>
        <p className="connect-intro">{t('pick.intro')}</p>
      </div>

      {begun.data && begun.data.length > 0 && (
        <section className="managed-resume" aria-label={t('pick.resume')}>
          <h4>{t('pick.resume')}</h4>
          {begun.data.map((connection) => (
            <div key={connection.id} className="managed-resume-row">
              <span>
                <strong>{connection.db.identifier}</strong>
                <span className={`managed-pill managed-pill-${connection.status}`}>
                  {t(
                    `pick.resumeState.${connection.status as 'provisioning' | 'ready' | 'failed'}`,
                  )}
                </span>
              </span>
              <Button variant="secondary" onClick={() => onResume(connection)}>
                {t('pick.resumeOpen')}
              </Button>
            </div>
          ))}
        </section>
      )}

      {discovered.isPending ? (
        <p className="managed-status" role="status">
          <LoaderCircle className="spin" size={14} aria-hidden="true" />
          {t('pick.loading')}
        </p>
      ) : discovered.isError ? (
        <div className="managed-status">
          <p className="form-error" role="alert">
            {t('pick.failed')} {discovered.error.message}
          </p>
          <Button variant="secondary" onClick={() => void discovered.refetch()}>
            <RotateCw size={14} aria-hidden="true" />
            {t('pick.retry')}
          </Button>
        </div>
      ) : databases && databases.length === 0 ? (
        <p className="managed-empty">{t('pick.empty')}</p>
      ) : (
        <ul className="managed-databases">
          {databases?.map((db) => (
            <li key={`${db.kind}:${db.identifier}`} className="managed-database">
              <span className="managed-database-icon" aria-hidden="true">
                {db.kind.startsWith('redshift') ? <Server size={18} /> : <Database size={18} />}
              </span>
              <span className="managed-database-text">
                <strong>{db.label || db.identifier}</strong>
                <span>
                  {t(`engine.${db.engine}`)} · {t(`kind.${db.kind}`)}
                  {db.version && <> · {t('pick.version', { version: db.version })}</>}
                </span>
                {db.label && db.label !== db.identifier && (
                  <code className="managed-database-id">{db.identifier}</code>
                )}
              </span>
              {db.status && (
                <span
                  className={`managed-pill ${/^available$/i.test(db.status) ? 'managed-pill-ready' : 'managed-pill-provisioning'}`}
                >
                  {db.status}
                </span>
              )}
              <Button
                aria-label={t('pick.connectNamed', { name: db.label || db.identifier })}
                onClick={() => onPick(db)}
              >
                {t('pick.connect')}
              </Button>
            </li>
          ))}
        </ul>
      )}

      <div className="managed-manual">
        <Button variant="ghost" onClick={onManual}>
          {t('pick.manual')}
        </Button>
        <span className="field-hint">{t('pick.manualHint')}</span>
      </div>
    </div>
  );
}
