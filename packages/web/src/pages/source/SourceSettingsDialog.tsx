import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Settings } from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { locale } from '../../i18n';
import {
  BUDGET_PRESETS,
  estimatedUsd,
  formatBudget,
  formatUsd,
  inUnit,
  UNIT_BYTES,
  type BudgetUnit,
} from '../../lib/budget';
import { keys } from '../../lib/query-keys';
import { connectionOf, sourcesApi, type SourceView } from '../../lib/sources';

const dateTime = (iso: string) =>
  new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(
    new Date(iso),
  );

type Row = { label: string; value: ReactNode; code?: boolean };

function Rows({ rows }: { rows: Row[] }) {
  return (
    <dl className="settings-rows">
      {rows.map((row) => (
        <div key={row.label}>
          <dt>{row.label}</dt>
          <dd>{row.code ? <code>{row.value}</code> : row.value}</dd>
        </div>
      ))}
    </dl>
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
    if (config.account_mode === 'current') {
      rows.push({ label: t('settings.account'), value: t('connect.account.current.title') });
      if (config.region)
        rows.push({ label: t('connect.region'), value: config.region, code: true });
    }
    if (config.role_arn) {
      rows.push(
        { label: t('settings.account'), value: accountOf(config.role_arn), code: true },
        { label: t('connect.roleArn'), value: config.role_arn, code: true },
        { label: t('connect.externalId'), value: trust.data?.external_id ?? '…', code: true },
        { label: t('connect.region'), value: config.region, code: true },
      );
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
      rows.push(
        { label: t('settings.workgroup'), value: config.workgroup, code: true },
        { label: t('connect.output'), value: config.output_location, code: true },
      );
    }
    return (
      <>
        <Rows rows={rows} />
        {config.account_mode === 'current' && config.region ? (
          <p className="field-hint">{t('connect.introCurrent')}</p>
        ) : config.role_arn ? (
          <p className="field-hint">{t('connect.externalIdHint')}</p>
        ) : (
          <p className="field-hint">{t('settings.editorsOnly')}</p>
        )}
      </>
    );
  }

  if (source.kind === 'csv_upload') {
    const config = source.config;
    return (
      <>
        <Rows
          rows={[
            method,
            { label: t('settings.glueDatabase'), value: config.glue_database, code: true },
          ]}
        />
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
                <td>{table.imported_at ? dateTime(table.imported_at) : t('detail.importing')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </>
    );
  }

  if (source.kind === 'warehouse_copy') {
    return (
      <Rows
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
}: {
  projectId: string;
  source: SourceView;
  canManage: boolean;
}) {
  const { t } = useTranslation('sources');
  const queryClient = useQueryClient();
  const budget = source.analysis_budget;
  const shown = inUnit(budget.bytes);
  const [amount, setAmount] = useState(String(shown.amount));
  const [unit, setUnit] = useState<BudgetUnit>(shown.unit);
  const [saved, setSaved] = useState(false);
  const hintId = useId();
  const bytes = amount.trim() === '' ? NaN : Math.round(Number(amount) * UNIT_BYTES[unit]);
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
  const range = {
    min: formatBudget(budget.min_bytes),
    max: formatBudget(budget.max_bytes),
  };
  const standing = budget.is_default
    ? t('settings.budget.isDefault')
    : t('settings.budget.isSet', { budget: formatBudget(budget.default_bytes) });

  if (!canManage) {
    return (
      <>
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
      <div className="budget-presets" role="group" aria-label={t('settings.budget.presets')}>
        {BUDGET_PRESETS.map((preset) => (
          <button
            key={preset}
            type="button"
            aria-pressed={bytes === preset}
            onClick={() => {
              setSaved(false);
              show(preset);
            }}
          >
            {formatBudget(preset)}
          </button>
        ))}
      </div>
      <div className="budget-input">
        <label className="field">
          {t('settings.budget.amount')}
          <input
            type="number"
            inputMode="decimal"
            min={0}
            step="any"
            value={amount}
            aria-describedby={hintId}
            aria-invalid={!inRange || undefined}
            onChange={(event) => {
              setSaved(false);
              setAmount(event.target.value);
            }}
          />
        </label>
        <label className="field">
          {t('settings.budget.unit')}
          <select
            value={unit}
            onChange={(event) => {
              setSaved(false);
              setUnit(event.target.value as BudgetUnit);
            }}
          >
            <option value="GiB">GiB</option>
            <option value="TiB">TiB</option>
          </select>
        </label>
      </div>
      <p className="budget-estimate" aria-live="polite">
        {inRange ? (
          <>
            <strong>
              {t('settings.budget.estimate', { cost: formatUsd(estimatedUsd(bytes)) })}
            </strong>
            <span>{t('settings.budget.estimateNote')}</span>
          </>
        ) : (
          <span className="budget-invalid">{t('settings.budget.range', range)}</span>
        )}
      </p>
      <p className="field-hint" id={hintId}>
        {standing} · {t('settings.budget.nextRun')}
      </p>
      {change.isError && (
        <p className="form-error" role="alert">
          {change.error.message}
        </p>
      )}
      <div className="budget-actions">
        {saved && (
          <span className="budget-saved" role="status">
            {t('settings.budget.saved')}
          </span>
        )}
        <Button
          variant="ghost"
          disabled={budget.is_default || change.isPending}
          onClick={() => change.mutate(null)}
        >
          {t('settings.budget.reset', { budget: formatBudget(budget.default_bytes) })}
        </Button>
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
 * of it may scan, and its history. A setting to come is a section more.
 */
export function SourceSettingsDialog({
  projectId,
  source,
  open,
  onClose,
  canEdit,
  canManage,
}: {
  projectId: string;
  source: SourceView;
  open: boolean;
  onClose: () => void;
  canEdit: boolean;
  /** The project's owners change settings; the others read them. */
  canManage: boolean;
}) {
  const { t } = useTranslation('sources');
  const idBase = useId();
  const sections = [
    {
      id: 'connection',
      title: t('settings.connection'),
      body: <ConnectionInfo projectId={projectId} source={source} canEdit={canEdit} />,
    },
    {
      id: 'budget',
      title: t('settings.budget.title'),
      body: <BudgetSettings projectId={projectId} source={source} canManage={canManage} />,
    },
    { id: 'history', title: t('settings.history'), body: <History source={source} /> },
  ];
  return (
    <Dialog
      open={open}
      title={t('settings.title', { name: source.name })}
      onClose={onClose}
      className="source-settings"
      wide
    >
      <div className="source-settings-body">
        {sections.map((section) => (
          <section
            key={section.id}
            className="settings-section glass"
            aria-labelledby={`${idBase}-${section.id}`}
          >
            <h3 id={`${idBase}-${section.id}`}>{section.title}</h3>
            {section.body}
          </section>
        ))}
      </div>
    </Dialog>
  );
}
