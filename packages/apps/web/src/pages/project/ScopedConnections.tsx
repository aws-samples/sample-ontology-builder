import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { locale } from '../../i18n';
import { ApiError } from '../../lib/api';
import {
  scopedConnectionsApi,
  type OwnedMcpConnection,
  type OwnedMcpConnections,
} from '../../lib/scoped-connections';

const day = (value: string) =>
  new Intl.DateTimeFormat(locale(), { dateStyle: 'medium' }).format(new Date(value));

/**
 * The person's own project-limited connections, each revocable after a confirmation.
 * `revision` changes when the dialog made one, so the list and its usage follow.
 */
export function ScopedConnections({
  projectId,
  revision,
  open,
  onToggle,
  onRevoked,
}: {
  projectId: string;
  revision: number;
  open: boolean;
  onToggle: (open: boolean) => void;
  onRevoked: (clientId: string) => void;
}) {
  const { t } = useTranslation('project');
  const [listed, setListed] = useState<OwnedMcpConnections | null>(null);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [confirming, setConfirming] = useState('');
  const [pending, setPending] = useState('');
  const [said, setSaid] = useState<{ text: string; alert: boolean } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    scopedConnectionsApi.list(projectId, controller.signal).then(
      (value) => {
        if (controller.signal.aborted) return;
        setListed(value);
        setFailed(false);
      },
      () => {
        if (!controller.signal.aborted) setFailed(true);
      },
    );
    return () => controller.abort();
  }, [projectId, revision, reload]);
  const names = (connection: OwnedMcpConnection) =>
    connection.projects.map((project) => project.name ?? t('mcp.connections.hidden')).join(', ');
  const revoke = async (clientId: string) => {
    setPending(clientId);
    setSaid(null);
    try {
      await scopedConnectionsApi.revoke(projectId, clientId);
      setSaid({ text: t('mcp.connections.revoked'), alert: false });
      onRevoked(clientId);
    } catch (failure) {
      // Already revoked elsewhere: the list read again says so.
      if (!(failure instanceof ApiError && failure.status === 404))
        setSaid({ text: t('mcp.connections.revokeFailed'), alert: true });
    } finally {
      setPending('');
      setConfirming('');
      setReload((value) => value + 1);
    }
  };
  return (
    <details
      className="mcp-scoped"
      open={open}
      onToggle={(event) => onToggle(event.currentTarget.open)}
    >
      <summary>
        <span>{t('mcp.connections.title')}</span>
        {listed && (
          <span className="mcp-scoped-usage">
            {t('mcp.connections.usage', { count: listed.count, limit: listed.limit })}
          </span>
        )}
      </summary>
      {failed && <p role="alert">{t('mcp.connections.failed')}</p>}
      {!listed && !failed && <p role="status">{t('mcp.connections.loading')}</p>}
      {listed && !listed.connections.length && <p>{t('mcp.connections.empty')}</p>}
      {said && (
        <p role={said.alert ? 'alert' : 'status'} className={said.alert ? 'form-error' : undefined}>
          {said.text}
        </p>
      )}
      {listed && listed.connections.length > 0 && (
        <ul>
          {listed.connections.map((connection) => (
            <li key={connection.client_id}>
              <div className="mcp-scoped-item">
                <span className="mcp-scoped-projects">{names(connection)}</span>
                <span className="field-hint">
                  {t('mcp.connections.created', { date: day(connection.created_at) })}
                  {connection.revoking && ` · ${t('mcp.connections.unfinished')}`}
                </span>
              </div>
              {confirming === connection.client_id ? (
                <div
                  className="mcp-scoped-confirm"
                  role="group"
                  aria-label={t('mcp.connections.confirmLabel', { projects: names(connection) })}
                >
                  <p>{t('mcp.connections.confirm')}</p>
                  <Button
                    variant="danger"
                    disabled={pending === connection.client_id}
                    onClick={() => void revoke(connection.client_id)}
                  >
                    {t(
                      pending === connection.client_id
                        ? 'mcp.connections.working'
                        : 'mcp.connections.confirmRevoke',
                    )}
                  </Button>
                  <Button
                    variant="ghost"
                    disabled={pending === connection.client_id}
                    onClick={() => setConfirming('')}
                  >
                    {t('mcp.connections.cancel')}
                  </Button>
                </div>
              ) : (
                <Button
                  variant="secondary"
                  aria-label={t('mcp.connections.revokeNamed', { projects: names(connection) })}
                  disabled={Boolean(pending)}
                  onClick={() => {
                    setSaid(null);
                    setConfirming(connection.client_id);
                  }}
                >
                  {t('mcp.connections.revoke')}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}
