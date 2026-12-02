import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ChevronDown } from 'lucide-react';
import { useId, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { CopyButton } from '../../components/CopyButton';
import { AnalysisBudgetFields } from '../../components/AnalysisBudgetFields';
import { Dialog } from '../../components/Dialog';
import { sourcesApi, type AthenaGlueAccess } from '../../lib/sources';
import { ApiError } from '../../lib/api';
import { discoveryOffered, useDiscoveredDatabases } from '../../lib/connections';
import { ManagedConnect } from './managed-connection/ManagedConnect';
import { CONNECTION_ICON } from './connection-icon';
import { fileUploadsEnabled } from '../../lib/sources';
import { keys } from '../../lib/query-keys';
import { DatabasePicker } from './DatabasePicker';
import { SourceContextFields, NO_ATTACHMENT } from '../source/SourceContextFields';
import { useConnectionContext } from '../../lib/source-context';
import {
  budgetBytes,
  budgetDraft,
  estimatedUsd,
  formatBudget,
  formatUsd,
  type BudgetDraft,
} from '../../lib/budget';

// Commercial Athena regions from the installed AWS SDK; Seoul is the default.
const REGIONS = [
  'ap-northeast-2',
  'af-south-1',
  'ap-east-1',
  'ap-east-2',
  'ap-northeast-1',
  'ap-northeast-3',
  'ap-south-1',
  'ap-south-2',
  'ap-southeast-1',
  'ap-southeast-2',
  'ap-southeast-3',
  'ap-southeast-4',
  'ap-southeast-5',
  'ap-southeast-6',
  'ap-southeast-7',
  'ca-central-1',
  'ca-west-1',
  'eu-central-1',
  'eu-central-2',
  'eu-north-1',
  'eu-south-1',
  'eu-south-2',
  'eu-west-1',
  'eu-west-2',
  'eu-west-3',
  'il-central-1',
  'me-central-1',
  'me-south-1',
  'mx-central-1',
  'sa-east-1',
  'us-east-1',
  'us-east-2',
  'us-west-1',
  'us-west-2',
] as const;

const EMPTY_ACCESS: AthenaGlueAccess = {
  role_arn: '',
  region: 'ap-northeast-2',
  table_bucket: '',
  catalog: '',
};

/**
 * Every way but CSV uses Athena, with current-account credentials or an external role:
 * the account's Glue catalog, an S3 table bucket's, or a catalog made in Athena
 * (a JDBC data source, a connector).
 */
type Catalog = 'glue' | 's3tables' | 'jdbc' | 'connector';

const METHODS = (['glue', 's3tables', 'jdbc', 'connector', 'csv'] as const).map((id) => ({
  id,
  icon: CONNECTION_ICON[id],
}));

/**
 * First how to connect and which account; then prove access and list granted databases,
 * then choose what to capture. Nothing is saved until the capture succeeds. A JDBC DB in
 * the account Knoria runs in is connected by Knoria itself (ManagedConnect) when the
 * install offers it; the catalog made by hand stays one click away.
 */
export function ConnectDatabaseDialog({
  projectId,
  open,
  onClose,
  onSaved,
  onChooseCsv,
}: {
  projectId: string;
  open: boolean;
  onClose: () => void;
  /** The source was created; its analysis has started. */
  onSaved: (sourceId: string) => void;
  /** CSV files are uploaded in their own dialog. */
  onChooseCsv: () => void;
}) {
  const { t } = useTranslation('sources');
  const { t: tc } = useTranslation('connections');
  const queryClient = useQueryClient();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  // JDBC by a catalog made by hand, instead of the one Knoria makes.
  const [manual, setManual] = useState(false);
  const [name, setName] = useState('');
  const [account, setAccount] = useState<'current' | 'external' | null>(null);
  const [access, setAccess] = useState(EMPTY_ACCESS);
  const [selected, setSelected] = useState<string[]>([]);
  const [workgroup, setWorkgroup] = useState('primary');
  const [output, setOutput] = useState('');
  const [budget, setBudget] = useState<BudgetDraft | null>(null);
  const [attachment, setAttachment] = useState(NO_ATTACHMENT);
  const connectionContext = useConnectionContext(projectId);
  const budgetHint = useId();
  const discovery = useDiscoveredDatabases(projectId, open && catalog === 'jdbc');
  // Asked and refused (the install does not make connections, or this person may not
  // have them made): only the hand-made path.
  const managedOffered = discoveryOffered(discovery.error);
  const managed = catalog === 'jdbc' && !manual && managedOffered;
  const ownerOnly =
    catalog === 'jdbc' && discovery.error instanceof ApiError && discovery.error.status === 403;

  // The External ID this project's sessions carry: Knoria makes it, the customer's role
  // trust names it, so only this project reaches that role.
  const trust = useQuery({
    queryKey: keys.sourceTrust(projectId),
    queryFn: () => sourcesApi.trust(projectId),
    enabled: open && account === 'external',
    staleTime: Infinity,
  });
  const test = useMutation({
    mutationFn: () => sourcesApi.listDatabases(projectId, access),
    onSuccess: ({ databases, workgroup, output_location }) => {
      const available = new Set(databases);
      setSelected((previous) =>
        previous.length > 0
          ? previous.filter((name) => available.has(name))
          : databases.length === 1
            ? databases
            : [],
      );
      if (workgroup) setWorkgroup(workgroup);
      if (output_location) setOutput(output_location);
    },
  });
  const create = useMutation({
    mutationFn: async () => {
      const config = {
        ...access,
        databases: selected,
        workgroup: workgroup.trim(),
        output_location: output.trim(),
        connection: catalog ?? undefined,
      };
      const budgetValue =
        test.data?.can_manage_budget && budget !== null ? budgetBytes(budget) : undefined;
      const draftId = await connectionContext(attachment.draftId, {
        name: name.trim(),
        config,
        budgetValue,
      });
      return sourcesApi.create(projectId, name.trim(), config, budgetValue, draftId);
    },
    onSuccess: async (source) => {
      await queryClient.invalidateQueries({ queryKey: keys.sources(projectId) });
      close();
      onSaved(source.id);
    },
  });

  function reset() {
    setName('');
    setAccount(null);
    setAccess(EMPTY_ACCESS);
    setSelected([]);
    setWorkgroup('primary');
    setOutput('');
    setBudget(null);
    setAttachment(NO_ATTACHMENT);
    test.reset();
    create.reset();
  }

  function close() {
    reset();
    setCatalog(null);
    setManual(false);
    onClose();
  }

  function choose(id: (typeof METHODS)[number]['id']) {
    if (id === 'csv') {
      close();
      onChooseCsv();
    } else {
      reset();
      setManual(false);
      setCatalog(id);
    }
  }

  // Changing how we connect invalidates the databases found with the old settings.
  function editAccess(change: Partial<AthenaGlueAccess>) {
    setAccess((current) => ({ ...current, ...change }));
    test.reset();
    setSelected([]);
  }

  function submitTest(event: FormEvent) {
    event.preventDefault();
    test.mutate();
  }

  function submitCreate(event: FormEvent) {
    event.preventDefault();
    if (budgetValid) create.mutate();
  }

  const current = account === 'current';
  const databases = test.data?.databases;
  const budgetInfo = test.data?.analysis_budget;
  const canManageBudget = test.data?.can_manage_budget === true;
  const chosenBudget = budget === null ? budgetInfo?.default_bytes : budgetBytes(budget);
  const budgetValid =
    !canManageBudget ||
    budget === null ||
    (budgetInfo !== undefined &&
      chosenBudget !== undefined &&
      Number.isFinite(chosenBudget) &&
      chosenBudget >= budgetInfo.min_bytes &&
      chosenBudget <= budgetInfo.max_bytes);
  const tables = catalog === 's3tables';
  const named = catalog === 'jdbc' || catalog === 'connector';
  const Intro = CONNECTION_ICON[catalog ?? 'glue'];
  // Namespaces are the databases of a table bucket.
  const unit = tables ? t('connect.namespace') : t('connect.database');

  const querySettings = (
    <div className="connect-row">
      <label className="field">
        Athena workgroup
        <input
          required
          readOnly={current}
          value={workgroup}
          onChange={(e) => setWorkgroup(e.target.value)}
        />
      </label>
      <label className="field">
        {t('connect.output')}
        <input
          required
          placeholder="s3://bucket/athena-results/"
          readOnly={current}
          value={output}
          onChange={(event) => setOutput(event.target.value)}
        />
      </label>
    </div>
  );

  return (
    <Dialog open={open} title={t('connect.title')} onClose={close} wide>
      {catalog === null ? (
        <div className="connect-db">
          <p className="connect-intro">{t('connect.choose')}</p>
          <div className="connect-methods">
            {METHODS.map((method) => (
              <button
                key={method.id}
                type="button"
                className="connect-method"
                onClick={() => choose(method.id)}
              >
                <method.icon size={20} aria-hidden="true" />
                <strong>
                  {t(
                    `connect.method.${method.id === 'csv' && fileUploadsEnabled() ? 'file' : method.id}.title`,
                  )}
                </strong>
                <span>
                  {t(
                    `connect.method.${method.id === 'csv' && fileUploadsEnabled() ? 'file' : method.id}.caption`,
                  )}
                </span>
              </button>
            ))}
          </div>
        </div>
      ) : managed ? (
        <ManagedConnect
          projectId={projectId}
          onBack={() => setCatalog(null)}
          onManual={() => setManual(true)}
          onSaved={(sourceId) => {
            close();
            onSaved(sourceId);
          }}
        />
      ) : (
        <div className="connect-db">
          <button
            type="button"
            className="connect-back"
            disabled={test.isPending || create.isPending}
            onClick={() => {
              if (account === null) {
                // Back from the hand-made JDBC path to the DBs Knoria found.
                if (catalog === 'jdbc' && manual && managedOffered) setManual(false);
                else setCatalog(null);
              }
              reset();
            }}
          >
            <ArrowLeft size={14} aria-hidden="true" />
            {t('connect.back')}
          </button>
          {account === null ? (
            <>
              {ownerOnly && <p className="field-hint">{tc('pick.ownerOnly')}</p>}
              <p className="connect-intro">{t('connect.chooseAccount')}</p>
              <div className="connect-methods">
                {(['current', 'external'] as const).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    className="connect-method"
                    onClick={() => {
                      setAccount(mode);
                      setAccess({
                        ...EMPTY_ACCESS,
                        ...(mode === 'current' ? { account_mode: mode } : {}),
                      });
                    }}
                  >
                    <strong>{t(`connect.account.${mode}.title`)}</strong>
                    <span>{t(`connect.account.${mode}.caption`)}</span>
                  </button>
                ))}
              </div>
            </>
          ) : (
            <>
              <p className="connect-intro">
                <Intro size={16} aria-hidden="true" />
                {t(`connect.intro.${catalog}`)}{' '}
                {t(current ? 'connect.introCurrent' : 'connect.introCommon')}
              </p>

              <form className="connect-step" onSubmit={submitTest}>
                <h3>{t('connect.stepAccess')}</h3>
                {!current && (
                  <label className="field">
                    {t('connect.roleArn')}
                    <input
                      required
                      placeholder="arn:aws:iam::123456789012:role/DataAccess"
                      value={access.role_arn}
                      onChange={(event) => editAccess({ role_arn: event.target.value })}
                    />
                  </label>
                )}
                {named && (
                  <label className="field">
                    {t('connect.catalog')}
                    <input
                      required
                      placeholder={t('connect.catalogPlaceholder')}
                      value={access.catalog}
                      onChange={(event) => editAccess({ catalog: event.target.value })}
                    />
                  </label>
                )}
                {tables && (
                  <label className="field">
                    {t('connect.tableBucket')}
                    <input
                      required
                      placeholder={t('connect.tableBucketPlaceholder')}
                      value={access.table_bucket}
                      onChange={(event) => editAccess({ table_bucket: event.target.value })}
                    />
                  </label>
                )}
                {!current && (trust.isPending || trust.data?.worker_role_arn) && (
                  <TrustValue
                    label={t('connect.workerRole')}
                    value={trust.data?.worker_role_arn}
                    copy={t('connect.copyRoleArn')}
                    hint={t('connect.workerRoleHint')}
                  />
                )}
                {!current && (
                  <TrustValue
                    label={t('connect.externalId')}
                    value={trust.data?.external_id}
                    copy={t('connect.copyExternalId')}
                    hint={t('connect.externalIdHint')}
                  />
                )}
                <div className="connect-access-row">
                  <label className="field">
                    {t('connect.region')}
                    <span className="connect-region-select">
                      <select
                        required
                        aria-label={t('connect.region')}
                        value={access.region}
                        onChange={(event) => editAccess({ region: event.target.value })}
                      >
                        {REGIONS.map((region) => (
                          <option key={region} value={region}>
                            {t(`connect.regions.${region}`)} ({region})
                          </option>
                        ))}
                      </select>
                      <ChevronDown size={16} aria-hidden="true" />
                    </span>
                  </label>
                  <Button
                    type="submit"
                    variant={databases ? 'secondary' : 'primary'}
                    disabled={
                      (!current && !access.role_arn.trim()) ||
                      (tables && !access.table_bucket.trim()) ||
                      (named && !access.catalog.trim()) ||
                      test.isPending
                    }
                  >
                    {test.isPending
                      ? t('connect.testing')
                      : databases
                        ? t('connect.retest')
                        : t('connect.test')}
                  </Button>
                </div>
                {test.isError && (
                  <p className="form-error" role="alert">
                    {test.error.message}
                  </p>
                )}
              </form>

              {databases && (
                <form className="connect-step" onSubmit={submitCreate}>
                  <h3>{t('connect.stepImport', { unit })}</h3>
                  {databases.length === 0 ? (
                    <p className="field-hint">{t('connect.nothingVisible', { unit })}</p>
                  ) : (
                    <DatabasePicker
                      databases={databases}
                      selected={selected}
                      onChange={setSelected}
                      unit={unit}
                    />
                  )}
                  <label className="field">
                    {t('csv.sourceName')}
                    <input
                      required
                      maxLength={80}
                      placeholder={t('connect.sourceNamePlaceholder')}
                      value={name}
                      onChange={(event) => setName(event.target.value)}
                    />
                  </label>
                  {current ? (
                    <details className="connect-query-settings">
                      <summary>{t('connect.automaticQuerySettings')}</summary>
                      {querySettings}
                    </details>
                  ) : (
                    querySettings
                  )}
                  {budgetInfo && (
                    <fieldset className="connect-budget budget-form">
                      <legend className="visually-hidden">{t('settings.budget.title')}</legend>
                      <div className="connect-budget-heading">
                        <strong>{t('settings.budget.title')}</strong>
                        {canManageBudget && budget !== null && (
                          <Button variant="ghost" onClick={() => setBudget(null)}>
                            {t('settings.budget.reset', {
                              budget: formatBudget(budgetInfo.default_bytes),
                            })}
                          </Button>
                        )}
                      </div>
                      {canManageBudget ? (
                        <>
                          <AnalysisBudgetFields
                            value={budget ?? budgetDraft(budgetInfo.default_bytes)}
                            onChange={setBudget}
                            minBytes={budgetInfo.min_bytes}
                            maxBytes={budgetInfo.max_bytes}
                            hintId={budgetHint}
                          />
                          <p className="field-hint" id={budgetHint}>
                            {budget === null
                              ? t('settings.budget.isDefault')
                              : t('settings.budget.isSet', {
                                  budget: formatBudget(budgetInfo.default_bytes),
                                })}
                            {' · '}
                            {t('connect.initialBudget')}
                          </p>
                        </>
                      ) : (
                        <>
                          <p className="budget-standing">
                            <strong>{formatBudget(budgetInfo.default_bytes)}</strong>
                            <span>
                              {t('settings.budget.estimate', {
                                cost: formatUsd(estimatedUsd(budgetInfo.default_bytes)),
                              })}
                            </span>
                          </p>
                          <p className="field-hint">
                            {t('settings.budget.ownersOnly')} · {t('connect.initialBudget')}
                          </p>
                        </>
                      )}
                    </fieldset>
                  )}
                  {create.isError && (
                    <p className="form-error" role="alert">
                      {create.error.message}
                    </p>
                  )}
                  <SourceContextFields projectId={projectId} onChange={setAttachment} />
                  <div className="connect-actions">
                    <Button variant="ghost" onClick={close}>
                      {t('csv.cancel')}
                    </Button>
                    <Button
                      type="submit"
                      disabled={
                        selected.length === 0 ||
                        !name.trim() ||
                        !output.trim() ||
                        !budgetValid ||
                        !attachment.ready ||
                        create.isPending
                      }
                    >
                      {create.isPending ? t('connect.capturing') : t('connect.create')}
                    </Button>
                  </div>
                </form>
              )}
            </>
          )}
        </div>
      )}
    </Dialog>
  );
}

/** One value the customer's role trust names, as Knoria made it: shown to copy, never typed. */
function TrustValue({
  label,
  value,
  copy,
  hint,
}: {
  label: string;
  value: string | null | undefined;
  copy: string;
  hint: string;
}) {
  const { t } = useTranslation('project');
  return (
    <div className="field">
      {label}
      <span className="connect-trust-value">
        <code className="connect-external-id">{value ?? '…'}</code>
        {value && (
          <CopyButton
            text={value}
            said={{ copy, copied: t('desk.copied'), failed: t('desk.copyFailed') }}
          />
        )}
      </span>
      <span className="field-hint">{hint}</span>
    </div>
  );
}
