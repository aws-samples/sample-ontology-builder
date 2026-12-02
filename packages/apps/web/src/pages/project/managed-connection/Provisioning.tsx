import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Circle, CircleSlash, LoaderCircle, RotateCcw, X } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../../components/Button';
import { ApiError } from '../../../lib/api';
import {
  connectionsApi,
  regionOf,
  settling,
  type ConnectionStep,
  type ManagedConnection,
} from '../../../lib/connections';
import { keys } from '../../../lib/query-keys';
import { sourcesApi } from '../../../lib/sources';
import { DatabasePicker } from '../DatabasePicker';
import { errorCode, sayError } from './wording';

/** How often a connection being made is read again. */
export const POLL_MS = 3000;

const STEP_ICON: Record<ConnectionStep['status'], typeof Check> = {
  pending: Circle,
  running: LoaderCircle,
  done: Check,
  skipped: CircleSlash,
  failed: X,
  undone: RotateCcw,
};

/**
 * A connection being made, step by step, read again every few seconds; once ready, its
 * schemas to pick and the source to save (its analysis starts); failed, what went wrong
 * in plain words, to try again or to remove.
 */
export function Provisioning({
  projectId,
  connectionId,
  defaultName,
  onRetry,
  onRemoved,
  onSaved,
}: {
  projectId: string;
  connectionId: string;
  defaultName: string;
  /** Start again from the checklist (the failed connection is removed first). */
  onRetry: () => void;
  onRemoved: () => void;
  onSaved: (sourceId: string) => void;
}) {
  const { t } = useTranslation('connections');
  const queryClient = useQueryClient();
  const connection = useQuery({
    queryKey: keys.connection(projectId, connectionId),
    queryFn: () => connectionsApi.get(projectId, connectionId),
    refetchInterval: (query) => (settling(query.state.data) ? POLL_MS : false),
  });
  const remove = useMutation({
    mutationFn: () => connectionsApi.remove(projectId, connectionId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.connections(projectId) }),
  });

  const data = connection.data;
  if (connection.isPending) {
    return (
      <p className="managed-status" role="status">
        <LoaderCircle className="spin" size={14} aria-hidden="true" />
        {t('progress.loading')}
      </p>
    );
  }
  if (!data || data.status === 'deleted') {
    const gone = connection.error instanceof ApiError && connection.error.status === 404;
    return (
      <div className="managed-step">
        <p className={gone || !connection.error ? 'managed-empty' : 'form-error'} role="alert">
          {gone || !connection.error ? t('progress.lost') : connection.error.message}
        </p>
        <div className="connect-actions">
          <Button variant="secondary" onClick={onRemoved}>
            {t('back')}
          </Button>
        </div>
      </div>
    );
  }
  if (data.status === 'ready') {
    return (
      <ReadyToSave
        projectId={projectId}
        connection={data}
        defaultName={defaultName}
        onSaved={onSaved}
      />
    );
  }

  const code = data.status === 'failed' ? errorCode(data) : '';
  // A failure undoes what was made; what could not be undone yet stays on the record.
  const leftover = data.error.startsWith('remove:') || data.made.length > 0;

  return (
    <div className="managed-step">
      <div className="managed-heading">
        <h3>{data.status === 'deleting' ? t('progress.deleting') : t('progress.title')}</h3>
        {data.status === 'provisioning' && <p className="connect-intro">{t('progress.note')}</p>}
      </div>
      <ol className="managed-steps">
        {(data.steps ?? []).map((step) => {
          const Icon = STEP_ICON[step.status];
          return (
            <li key={step.name} className={`managed-step-row is-${step.status}`}>
              <Icon
                size={14}
                className={step.status === 'running' ? 'spin' : undefined}
                aria-hidden="true"
              />
              <span>{t(`progress.step.${step.name}`)}</span>
              <span className="managed-step-state">{t(`progress.state.${step.status}`)}</span>
            </li>
          );
        })}
      </ol>

      {data.status === 'failed' && (
        <div className="managed-failure" role="alert">
          <p>
            <strong>{t('progress.failed')}</strong> {sayError(t, code)}
          </p>
          <p className="field-hint">{leftover ? t('progress.leftover') : t('progress.cleaned')}</p>
          <details className="connect-query-settings">
            <summary>{t('details')}</summary>
            <p className="field-hint">
              {t('progress.code')}: <code>{data.error || code}</code>
            </p>
          </details>
          {remove.isError && <p className="form-error">{remove.error.message}</p>}
          <div className="connect-actions">
            <Button
              variant="ghost"
              disabled={remove.isPending}
              onClick={() => remove.mutate(undefined, { onSuccess: onRemoved })}
            >
              {remove.isPending ? t('progress.removing') : t('progress.remove')}
            </Button>
            <Button
              disabled={remove.isPending}
              // The failed one goes first, whether or not it goes cleanly: a new one is
              // made from the checklist again.
              onClick={() => remove.mutate(undefined, { onSettled: onRetry })}
            >
              {t('progress.retry')}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function ReadyToSave({
  projectId,
  connection,
  defaultName,
  onSaved,
}: {
  projectId: string;
  connection: ManagedConnection;
  defaultName: string;
  onSaved: (sourceId: string) => void;
}) {
  const { t } = useTranslation('connections');
  const queryClient = useQueryClient();
  const schemas = connection.databases;
  const [selected, setSelected] = useState<string[]>(schemas);
  const [name, setName] = useState(defaultName || connection.db.identifier);
  const save = useMutation({
    // How it is reached is the record's; the server takes it from there and keeps of this
    // config the schemas picked. Sent whole so it reads as any JDBC source's.
    mutationFn: () =>
      sourcesApi.create(
        projectId,
        name.trim(),
        {
          account_mode: 'external',
          role_arn: connection.reader_role_arn,
          region: regionOf(connection.availability_zone),
          table_bucket: '',
          catalog: connection.catalog,
          connection: 'jdbc',
          databases: selected,
          workgroup: connection.workgroup,
          output_location: connection.output_location,
        },
        undefined,
        undefined,
        connection.id,
      ),
    onSuccess: async (source) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.sources(projectId) }),
        queryClient.invalidateQueries({ queryKey: keys.connections(projectId) }),
      ]);
      onSaved(source.id);
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (selected.length > 0 && name.trim()) save.mutate();
  }

  return (
    <form className="managed-step" onSubmit={submit}>
      <div className="managed-heading">
        <h3>{t('ready.title')}</h3>
        <p className="connect-intro">
          {connection.db.identifier} · {connection.db.database}
        </p>
      </div>
      {schemas.length === 0 ? (
        <p className="managed-empty">{t('ready.none')}</p>
      ) : (
        <DatabasePicker
          databases={schemas}
          selected={selected}
          onChange={setSelected}
          unit={t('ready.schema')}
        />
      )}
      <label className="field">
        {t('ready.name')}
        <input
          required
          maxLength={80}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </label>
      <p className="field-hint">{t('ready.firstQuery')}</p>
      {save.isError && (
        <p className="form-error" role="alert">
          {save.error.message}
        </p>
      )}
      <div className="connect-actions">
        <Button type="submit" disabled={selected.length === 0 || !name.trim() || save.isPending}>
          {save.isPending ? t('ready.saving') : t('ready.start')}
        </Button>
      </div>
    </form>
  );
}
