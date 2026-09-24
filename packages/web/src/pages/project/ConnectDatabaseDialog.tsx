import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Blocks,
  ChevronDown,
  Database,
  FileSpreadsheet,
  Plug,
  Table2,
  type LucideIcon,
} from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { sourcesApi, type AthenaGlueAccess } from '../../lib/sources';

const EMPTY_ACCESS: AthenaGlueAccess = {
  role_arn: '',
  region: 'ap-northeast-2',
  external_id: '',
  table_bucket: '',
  catalog: '',
};

/**
 * Every way but CSV is one path (the customer's role, Athena); only the catalog differs:
 * the account's Glue catalog, an S3 table bucket's, or one the customer made in Athena
 * (a JDBC data source, a connector).
 */
type Catalog = 'glue' | 's3tables' | 'jdbc' | 'connector';

const METHODS: { id: Catalog | 'csv'; icon: LucideIcon }[] = [
  { id: 'glue', icon: Database },
  { id: 's3tables', icon: Table2 },
  { id: 'jdbc', icon: Plug },
  { id: 'connector', icon: Blocks },
  { id: 'csv', icon: FileSpreadsheet },
];

/**
 * First how to connect; then, for a catalog, two steps: prove access (role → databases),
 * then choose what to capture. Nothing is saved until the capture succeeds.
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
  const queryClient = useQueryClient();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [name, setName] = useState('');
  const [access, setAccess] = useState(EMPTY_ACCESS);
  const [advanced, setAdvanced] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [workgroup, setWorkgroup] = useState('primary');
  const [output, setOutput] = useState('');

  const test = useMutation({
    mutationFn: () => sourcesApi.listDatabases(projectId, access),
    onSuccess: ({ databases }) => setSelected(databases.length === 1 ? databases : []),
  });
  const create = useMutation({
    mutationFn: () =>
      sourcesApi.create(projectId, name.trim(), {
        ...access,
        databases: selected,
        workgroup: workgroup.trim(),
        output_location: output.trim(),
      }),
    onSuccess: async (source) => {
      await queryClient.invalidateQueries({ queryKey: ['sources', projectId] });
      close();
      onSaved(source.id);
    },
  });

  function reset() {
    setName('');
    setAccess(EMPTY_ACCESS);
    setAdvanced(false);
    setSelected([]);
    setWorkgroup('primary');
    setOutput('');
    test.reset();
    create.reset();
  }

  function close() {
    reset();
    setCatalog(null);
    onClose();
  }

  function choose(id: (typeof METHODS)[number]['id']) {
    if (id === 'csv') {
      close();
      onChooseCsv();
    } else {
      reset();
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
    create.mutate();
  }

  const databases = test.data?.databases;
  const tables = catalog === 's3tables';
  const named = catalog === 'jdbc' || catalog === 'connector';
  // Namespaces are the databases of a table bucket.
  const unit = tables ? t('connect.namespace') : t('connect.database');
  const toggle = (database: string) =>
    setSelected((current) =>
      current.includes(database) ? current.filter((d) => d !== database) : [...current, database],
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
                <strong>{t(`connect.method.${method.id}.title`)}</strong>
                <span>{t(`connect.method.${method.id}.caption`)}</span>
              </button>
            ))}
          </div>
        </div>
      ) : (
        <div className="connect-db">
          <button type="button" className="connect-back" onClick={() => setCatalog(null)}>
            <ArrowLeft size={14} aria-hidden="true" />
            {t('connect.back')}
          </button>
          <p className="connect-intro">
            {tables ? (
              <Table2 size={16} aria-hidden="true" />
            ) : (
              <Database size={16} aria-hidden="true" />
            )}
            {t(`connect.intro.${catalog}`)} {t('connect.introCommon')}
          </p>

          <form className="connect-step" onSubmit={submitTest}>
            <h3>{t('connect.stepAccess')}</h3>
            <label className="field">
              {t('connect.roleArn')}
              <input
                required
                placeholder="arn:aws:iam::123456789012:role/DataAccess"
                value={access.role_arn}
                onChange={(event) => editAccess({ role_arn: event.target.value })}
              />
            </label>
            <label className="field">
              {t('connect.region')}
              <input
                required
                value={access.region}
                onChange={(event) => editAccess({ region: event.target.value })}
              />
            </label>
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
            <button
              type="button"
              className="connect-advanced"
              aria-expanded={advanced}
              onClick={() => setAdvanced((value) => !value)}
            >
              <ChevronDown size={14} aria-hidden="true" />
              {t('connect.advanced')}
            </button>
            {advanced && (
              <label className="field">
                {t('connect.externalId')}
                <input
                  value={access.external_id}
                  onChange={(event) => editAccess({ external_id: event.target.value })}
                />
                <span className="field-hint">{t('connect.externalIdHint')}</span>
              </label>
            )}
            {test.isError && (
              <p className="form-error" role="alert">
                {test.error.message}
              </p>
            )}
            <div className="connect-actions">
              <Button
                type="submit"
                variant={databases ? 'secondary' : 'primary'}
                disabled={
                  !access.role_arn.trim() ||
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
          </form>

          {databases && (
            <form className="connect-step" onSubmit={submitCreate}>
              <h3>{t('connect.stepImport', { unit })}</h3>
              {databases.length === 0 ? (
                <p className="field-hint">{t('connect.nothingVisible', { unit })}</p>
              ) : (
                <fieldset className="connect-databases">
                  <legend className="visually-hidden">{unit}</legend>
                  {databases.map((database) => (
                    <label key={database}>
                      <input
                        type="checkbox"
                        checked={selected.includes(database)}
                        onChange={() => toggle(database)}
                      />
                      {database}
                    </label>
                  ))}
                </fieldset>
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
              <div className="connect-row">
                <label className="field">
                  Athena workgroup
                  <input
                    required
                    value={workgroup}
                    onChange={(e) => setWorkgroup(e.target.value)}
                  />
                </label>
                <label className="field">
                  {t('connect.output')}
                  <input
                    required
                    placeholder="s3://bucket/athena-results/"
                    value={output}
                    onChange={(event) => setOutput(event.target.value)}
                  />
                </label>
              </div>
              {create.isError && (
                <p className="form-error" role="alert">
                  {create.error.message}
                </p>
              )}
              <div className="connect-actions">
                <Button variant="ghost" onClick={close}>
                  {t('csv.cancel')}
                </Button>
                <Button
                  type="submit"
                  disabled={
                    selected.length === 0 || !name.trim() || !output.trim() || create.isPending
                  }
                >
                  {create.isPending ? t('connect.capturing') : t('connect.create')}
                </Button>
              </div>
            </form>
          )}
        </div>
      )}
    </Dialog>
  );
}
