import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, Settings, Trash2 } from 'lucide-react';
import { useId, useState, type FormEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { AnalysisBudgetFields } from '../../components/AnalysisBudgetFields';
import { Dialog } from '../../components/Dialog';
import { locale } from '../../i18n';
import {
  budgetBytes,
  estimatedUsd,
  formatBudget,
  formatUsd,
  inUnit,
  type BudgetUnit,
} from '../../lib/budget';
import { keys } from '../../lib/query-keys';
import { connectionOf, sourcesApi, type SourceView } from '../../lib/sources';

const dateTime = (iso: string) =>
  new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(
    new Date(iso),
  );

type Row = { label: string; value: ReactNode; code?: boolean };

function Rows({ rows, overview = false }: { rows: Row[]; overview?: boolean }) {
  return (
    <dl className={`settings-rows${overview ? ' settings-overview' : ''}`}>
      {rows.map((row) => (
        <div key={row.label}>
          <dt>{row.label}</dt>
          <dd>{row.code ? <code>{row.value}</code> : row.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Details({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="settings-details">
      <summary>
        <span>{title}</span>
        <ChevronDown size={15} aria-hidden="true" />
      </summary>
      <div className="settings-details-body">{children}</div>
    </details>
  );
}

/** The account a role is in: arn:aws:iam::<account>:role/<name>. */
const accountOf = (roleArn: string) => roleArn.split(':')[4] ?? '';

/**
 * How the source is reached, as it was connected. Nothing secret is kept on a source:
 * Knoria reaches a customer's warehouse through their role, with the project's External ID.
 * What only editors may read (the role, where results go) the API leaves empty for others.
 */
function ConnectionInfo({
  projectId,
  source,
  canEdit,
}: {
  projectId: string;
  source: SourceView;
  canEdit: boolean;
}) {
  const { t } = useTranslation('sources');
  const athena = source.kind === 'athena_glue';
  const trust = useQuery({
    queryKey: keys.sourceTrust(projectId),
    queryFn: () => sourcesApi.trust(projectId),
    enabled: athena && source.config.account_mode !== 'current' && canEdit,
    staleTime: Infinity,
  });
  const method = {
    label: t('settings.method'),
    value: t(`connect.method.${connectionOf(source)}.title`),
  };

  if (source.kind === 'athena_glue') {
    const config = source.config;
    const rows: Row[] = [method];
    const details: Row[] = [];
    if (config.account_mode === 'current') {
      rows.push({ label: t('settings.account'), value: t('connect.account.current.title') });
    } else if (config.role_arn) {
      rows.push({ label: t('settings.account'), value: accountOf(config.role_arn), code: true });
      details.push(
        { label: t('connect.roleArn'), value: config.role_arn, code: true },
        { label: t('connect.externalId'), value: trust.data?.external_id ?? '…', code: true },
      );
    }
    if (config.region) {
      rows.push({ label: t('connect.region'), value: config.region, code: true });
    }
    if (config.table_bucket) {
      rows.push({ label: t('connect.tableBucket'), value: config.table_bucket, code: true });
    }
    if (config.catalog) {
      rows.push({ label: t('connect.catalog'), value: config.catalog, code: true });
    }
    rows.push({
      label: config.table_bucket ? t('connect.namespace') : t('settings.glueDatabases'),
      value: (
        <span className="settings-list">
          {config.databases.map((name) => (
            <code key={name}>{name}</code>
          ))}
        </span>
      ),
    });
    if (config.output_location) {
      details.push(
        { label: t('settings.workgroup'), value: config.workgroup, code: true },
        { label: t('connect.output'), value: config.output_location, code: true },
      );
    }
    return (
      <>
        <Rows rows={rows} overview />
        {details.length > 0 && (
          <Details title={t('settings.connectionDetails')}>
            <Rows rows={details} />
            {config.role_arn && <p className="field-hint">{t('connect.externalIdHint')}</p>}
          </Details>
        )}
        {!config.region && <p className="field-hint">{t('settings.editorsOnly')}</p>}
      </>
    );
  }

  if (source.kind === 'csv_upload' || source.kind === 'file_upload') {
    const config = source.config;
    return (
      <>
        <Rows
          overview
          rows={[
            method,
            { label: t('settings.glueDatabase'), value: config.glue_database, code: true },
          ]}
        />
        <Details title={t('settings.fileList', { count: config.tables.length })}>
          <div className="settings-files-wrap">
            <table className="settings-files">
              <thead>
                <tr>
                  <th scope="col">{t('settings.table')}</th>
                  <th scope="col">{t('settings.file')}</th>
                  <th scope="col">{t('settings.uploadedAt')}</th>
                </tr>
              </thead>
              <tbody>
                {config.tables.map((table) => (
                  <tr key={table.table_name}>
                    <td>
                      <code>{table.table_name}</code>
                    </td>
                    <td>{table.file_name}</td>
                    <td>
                      {table.imported_at ? dateTime(table.imported_at) : t('detail.importing')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Details>
      </>
    );
  }

  if (source.kind === 'warehouse_copy') {
    return (
      <Rows
        overview
        rows={[
          method,
          { label: t('settings.copyDatabase'), value: source.config.glue_database, code: true },
          { label: t('settings.importId'), value: source.config.import_id, code: true },
          { label: t('settings.copiedAt'), value: dateTime(source.created_at) },
        ]}
      />
    );
  }
  // A kind this screen does not know yet (drift.ts fails the build on one).
  return <Rows rows={[method]} />;
}

/**
 * What one analysis of the source may scan, and roughly what that costs. Owners set it;
 * the others see it as it stands. A run already going keeps the budget it started with.
 */
function BudgetSettings({
  projectId,
  source,
  canManage,
  headingId,
}: {
  projectId: string;
  source: SourceView;
  canManage: boolean;
  headingId: string;
}) {
  const { t } = useTranslation('sources');
  const queryClient = useQueryClient();
  const budget = source.analysis_budget;
  const shown = inUnit(budget.bytes);
  const [amount, setAmount] = useState(String(shown.amount));
  const [unit, setUnit] = useState<BudgetUnit>(shown.unit);
  const [saved, setSaved] = useState(false);
  const hintId = useId();
  const bytes = budgetBytes({ amount, unit });
  const inRange = Number.isFinite(bytes) && bytes >= budget.min_bytes && bytes <= budget.max_bytes;
  const show = (value: number) => {
    const next = inUnit(value);
    setAmount(String(next.amount));
    setUnit(next.unit);
  };
  const change = useMutation({
    mutationFn: (value: number | null) =>
      sourcesApi.changeSettings(projectId, source.id, { analysis_budget_bytes: value }),
    onMutate: () => setSaved(false),
    onSuccess: async (changed) => {
      queryClient.setQueryData(keys.source(projectId, source.id), changed);
      show(changed.analysis_budget.bytes);
      setSaved(true);
      await queryClient.invalidateQueries({ queryKey: keys.sources(projectId), exact: true });
    },
  });
  const standing = budget.is_default
    ? t('settings.budget.isDefault')
    : t('settings.budget.isSet', { budget: formatBudget(budget.default_bytes) });

  const heading = (
    <div className="settings-section-heading">
      <h3 id={headingId}>{t('settings.budget.title')}</h3>
      {canManage && !budget.is_default && (
        <Button variant="ghost" disabled={change.isPending} onClick={() => change.mutate(null)}>
          {t('settings.budget.reset', { budget: formatBudget(budget.default_bytes) })}
        </Button>
      )}
    </div>
  );

  if (!canManage) {
    return (
      <>
        {heading}
        <p className="budget-standing">
          <strong>{formatBudget(budget.bytes)}</strong>
          <span>
            {t('settings.budget.estimate', { cost: formatUsd(estimatedUsd(budget.bytes)) })}
          </span>
        </p>
        <p className="field-hint">
          {standing} · {t('settings.budget.ownersOnly')}
        </p>
      </>
    );
  }

  return (
    <form
      className="budget-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (inRange) change.mutate(bytes);
      }}
    >
      {heading}
      <AnalysisBudgetFields
        value={{ amount, unit }}
        onChange={(next) => {
          setSaved(false);
          setAmount(next.amount);
          setUnit(next.unit);
        }}
        minBytes={budget.min_bytes}
        maxBytes={budget.max_bytes}
        hintId={hintId}
      />
      {change.isError && (
        <p className="form-error" role="alert">
          {change.error.message}
        </p>
      )}
      <div className="settings-budget-footer">
        <div className="settings-budget-note">
          <p className="field-hint" id={hintId}>
            {standing} · {t('settings.budget.nextRun')}
          </p>
          {saved && (
            <span className="budget-saved" role="status">
              {t('settings.budget.saved')}
            </span>
          )}
        </div>
        <Button type="submit" disabled={!inRange || bytes === budget.bytes || change.isPending}>
          {t('settings.budget.save')}
        </Button>
      </div>
    </form>
  );
}

/** Who made the source and when, and when it or its settings last changed. */
function History({ source }: { source: SourceView }) {
  const { t } = useTranslation('sources');
  const by = (when: string, who: string) =>
    who ? t('settings.atBy', { when: dateTime(when), who }) : dateTime(when);
  const rows: Row[] = [
    { label: t('settings.createdAt'), value: by(source.created_at, source.created_by) },
    { label: t('settings.updatedAt'), value: dateTime(source.updated_at) },
  ];
  if (source.capture) {
    rows.push({ label: t('settings.capturedAt'), value: dateTime(source.capture.captured_at) });
  }
  if (source.settings_changed_at) {
    rows.push({
      label: t('settings.settingsChangedAt'),
      value: by(source.settings_changed_at, source.settings_changed_by),
    });
  }
  return <Rows rows={rows} />;
}

/**
 * Deleting the source, the owners' alone and not to be undone: one line until asked (the
 * settings keep their compact height), then what goes is said for its kind (an upload's files and data; a connection only, a customer's warehouse left as it
 * is), and its name is typed again before the button works.
 */
function DeleteSource({
  projectId,
  source,
  headingId,
  onDeleted,
}: {
  projectId: string;
  source: SourceView;
  headingId: string;
  onDeleted: () => void;
}) {
  const { t } = useTranslation('sources');
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const [typed, setTyped] = useState('');
  const uploaded = source.kind === 'csv_upload' || source.kind === 'file_upload';
  const remove = useMutation({
    mutationFn: () => sourcesApi.remove(projectId, source.id),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: keys.sources(projectId) }),
        queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) }),
      ]);
      onDeleted();
    },
  });
  const named = typed.trim() === source.name;
  return (
    <>
      <div className="settings-section-heading">
        <h3 id={headingId}>{t('settings.remove.title')}</h3>
        {!asking && (
          <Button variant="ghost" className="settings-remove-open" onClick={() => setAsking(true)}>
            <Trash2 size={15} aria-hidden="true" />
            {t('settings.remove.open')}
          </Button>
        )}
      </div>
      {asking && (
        <form
          className="settings-remove-form"
          onSubmit={(event: FormEvent) => {
            event.preventDefault();
            if (named) remove.mutate();
          }}
        >
          <p className="field-hint">{t('settings.remove.lead')}</p>
          <ul className="settings-remove-what">
            <li>{t('settings.remove.what.knowledge')}</li>
            <li>
              {t(uploaded ? 'settings.remove.what.files' : 'settings.remove.what.connection')}
            </li>
            <li>{t('settings.remove.what.kept')}</li>
          </ul>
          <label className="field">
            <span>{t('settings.remove.type', { name: source.name })}</span>
            <input
              autoFocus
              value={typed}
              placeholder={source.name}
              onChange={(event) => setTyped(event.target.value)}
            />
          </label>
          {remove.isError && (
            <p className="form-error" role="alert">
              {remove.error.message}
            </p>
          )}
          <div className="settings-remove-actions">
            <Button
              variant="ghost"
              onClick={() => {
                setAsking(false);
                setTyped('');
                remove.reset();
              }}
            >
              {t('settings.remove.cancel')}
            </Button>
            <Button type="submit" variant="danger" disabled={!named || remove.isPending}>
              {remove.isPending ? t('settings.remove.deleting') : t('settings.remove.submit')}
            </Button>
          </div>
        </form>
      )}
    </>
  );
}

/** The gear that opens a source's settings: in its header, and on its card in the list. */
export function SourceSettingsButton({
  label,
  onClick,
  className,
}: {
  label: string;
  onClick: () => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      className={['source-settings-button', className].filter(Boolean).join(' ')}
      aria-label={label}
      title={label}
      aria-haspopup="dialog"
      onClick={onClick}
    >
      <Settings size={17} aria-hidden="true" />
    </button>
  );
}

/**
 * A source's settings, in sections: how it is connected (read only), what an analysis
 * of it may scan, its history, and (its owners') deleting it. A setting to come is a
 * section more.
 */
export function SourceSettingsDialog({
  projectId,
  source,
  open,
  onClose,
  canEdit,
  canManage,
  onDeleted,
}: {
  projectId: string;
  source: SourceView;
  open: boolean;
  onClose: () => void;
  canEdit: boolean;
  /** The project's owners change settings; the others read them. */
  canManage: boolean;
  /** After the source is deleted (its owners alone): back to the sources. */
  onDeleted?: () => void;
}) {
  const { t } = useTranslation('sources');
  const idBase = useId();
  return (
    <Dialog
      open={open}
      title={t('settings.title', { name: source.name })}
      onClose={onClose}
      className="source-settings"
      wide
    >
      <div className="source-settings-body">
        <section className="settings-section settings-budget" aria-labelledby={`${idBase}-budget`}>
          <BudgetSettings
            projectId={projectId}
            source={source}
            canManage={canManage}
            headingId={`${idBase}-budget`}
          />
        </section>
        <section className="settings-section" aria-labelledby={`${idBase}-connection`}>
          <h3 id={`${idBase}-connection`}>{t('settings.connection')}</h3>
          <ConnectionInfo projectId={projectId} source={source} canEdit={canEdit} />
        </section>
        <Details title={t('settings.history')}>
          <section aria-label={t('settings.history')}>
            <History source={source} />
          </section>
        </Details>
        {canManage && onDeleted && source.kind !== 'warehouse_copy' && (
          <section
            className="settings-section settings-remove"
            aria-labelledby={`${idBase}-remove`}
          >
            <DeleteSource
              projectId={projectId}
              source={source}
              headingId={`${idBase}-remove`}
              onDeleted={() => {
                onClose();
                onDeleted();
              }}
            />
          </section>
        )}
      </div>
    </Dialog>
  );
}
