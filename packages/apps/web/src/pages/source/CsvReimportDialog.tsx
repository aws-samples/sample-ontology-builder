import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, FileSpreadsheet, RefreshCw, Upload, X } from 'lucide-react';
import { useState, type DragEvent, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { Select } from '../../components/Select';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import {
  csvApi,
  type ColumnType,
  type CsvPreview,
  type CsvReimport,
  type Source,
} from '../../lib/sources';

type CsvSource = Extract<Source, { kind: 'csv_upload' }>;

type Item = {
  key: string;
  file: File;
  progress: number;
  preview?: CsvPreview;
  error?: string;
  /** The source's table this file is read again for; empty: none. */
  table: string;
};

/** The re-import's answer, with each table's column types as they stood when it began. */
type Started = { out: CsvReimport; before: Record<string, Record<string, ColumnType>> };

const ACCEPT = '.csv,.tsv,.txt,text/csv,text/tab-separated-values';

/**
 * A CSV source's tables imported again with today's types, under the same table and
 * column names (the knowledge built on them stays theirs). A table's kept upload lasts
 * 7 days: past them its file is uploaded again here and previewed, and the preview's
 * table name says which table it is read for.
 */
export function CsvReimportDialog({
  projectId,
  source,
  open,
  onClose,
}: {
  projectId: string;
  /** Read live while it imports (useSourceRecord): its status and tables as they land. */
  source: CsvSource;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation('sources');
  const queryClient = useQueryClient();
  const [items, setItems] = useState<Item[]>([]);
  const [dragging, setDragging] = useState(false);
  const [started, setStarted] = useState<Started | null>(null);
  const names = source.config.tables.map((table) => table.table_name);

  const update = (key: string, change: Partial<Item>) =>
    setItems((current) =>
      current.map((item) => (item.key === key ? { ...item, ...change } : item)),
    );

  async function addFiles(files: FileList | File[] | null) {
    const added = Array.from(files ?? []).map((file) => ({
      key: `${file.name}-${file.size}-${crypto.randomUUID()}`,
      file,
      progress: 0,
      table: '',
    }));
    setItems((current) => [...current, ...added]);
    await Promise.all(
      added.map(async (item) => {
        try {
          const preview = await csvApi.upload(projectId, item.file, (progress) =>
            update(item.key, { progress }),
          );
          // The preview names the table the file would make: this source's table of
          // that name, unless another file already goes there.
          setItems((current) =>
            current.map((each) =>
              each.key !== item.key
                ? each
                : {
                    ...each,
                    preview,
                    progress: 1,
                    table:
                      names.includes(preview.spec.table_name) &&
                      !current.some((other) => other.table === preview.spec.table_name)
                        ? preview.spec.table_name
                        : '',
                  },
            ),
          );
        } catch (error) {
          update(item.key, { error: (error as Error).message });
        }
      }),
    );
  }

  const busy = items.some((item) => !item.preview && !item.error);
  const chosen = items.filter((item) => item.preview && item.table);
  const withoutFile = names.filter((name) => !chosen.some((item) => item.table === name));
  const submit = useMutation({
    mutationFn: async () => {
      const before = Object.fromEntries(
        source.config.tables.map((table) => [
          table.table_name,
          Object.fromEntries(table.spec.columns.map((column) => [column.name, column.type])),
        ]),
      );
      const uploads = Object.fromEntries(
        chosen.map((item) => [item.table, item.preview!.upload_id]),
      );
      return { out: await csvApi.reimportTables(projectId, source.id, uploads), before };
    },
    onSuccess: async (result) => {
      setStarted(result);
      await queryClient.invalidateQueries({ queryKey: keys.sources(projectId) });
    },
  });

  function close() {
    setItems([]);
    setDragging(false);
    setStarted(null);
    submit.reset();
    onClose();
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    submit.mutate();
  }

  return (
    <Dialog
      open={open}
      title={t('reimport.title')}
      onClose={close}
      wide
      className="file-upload-dialog"
    >
      {started ? (
        <ReimportOutcome source={source} started={started} onClose={close} />
      ) : (
        <form className="csv-upload" onSubmit={onSubmit}>
          <p className="connect-intro">
            <RefreshCw size={16} aria-hidden="true" />
            {t('reimport.intro')}
          </p>

          <label
            className="csv-drop"
            data-dragging={dragging}
            onDragOver={(event: DragEvent) => {
              event.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(event: DragEvent) => {
              event.preventDefault();
              setDragging(false);
              void addFiles(event.dataTransfer.files);
            }}
          >
            <Upload size={20} aria-hidden="true" />
            <span>{t('csv.choose')}</span>
            <input
              type="file"
              accept={ACCEPT}
              multiple
              className="visually-hidden"
              onChange={(event) => {
                void addFiles(event.target.files);
                event.target.value = '';
              }}
            />
          </label>

          <ul className="csv-files">
            {items.map((item) => (
              <li key={item.key} className="csv-file" aria-label={item.file.name}>
                <div className="csv-file-row">
                  <FileSpreadsheet size={16} aria-hidden="true" />
                  <span className="csv-file-name">
                    <strong title={item.file.name}>{item.file.name}</strong>
                    {item.preview && (
                      <small>
                        {t('csv.columnCount', { count: item.preview.spec.columns.length })} ·{' '}
                        {item.preview.encoding === 'cp949' ? 'CP949' : 'UTF-8'}
                      </small>
                    )}
                  </span>
                  <button
                    type="button"
                    className="csv-remove"
                    aria-label={t('csv.remove', { file: item.file.name })}
                    onClick={() => setItems((current) => current.filter((i) => i.key !== item.key))}
                  >
                    <X size={15} aria-hidden="true" />
                  </button>
                </div>
                {item.preview && (
                  <div className="file-output">
                    <div className="file-output-heading">
                      <label className="file-output-name">
                        <span>{t('reimport.goesTo')}</span>
                        <Select
                          aria-label={t('reimport.tableOf', { file: item.file.name })}
                          value={item.table}
                          onChange={(event) => update(item.key, { table: event.target.value })}
                        >
                          <option value="">{t('reimport.noTable')}</option>
                          {names.map((name) => (
                            <option
                              key={name}
                              value={name}
                              disabled={items.some(
                                (other) => other.key !== item.key && other.table === name,
                              )}
                            >
                              {name}
                            </option>
                          ))}
                        </Select>
                      </label>
                    </div>
                    {!item.table && (
                      <p className="field-hint">
                        {names.includes(item.preview.spec.table_name)
                          ? t('reimport.tableTaken', { table: item.preview.spec.table_name })
                          : t('reimport.noSuchTable', { table: item.preview.spec.table_name })}
                      </p>
                    )}
                  </div>
                )}
                {item.error ? (
                  <p className="form-error" role="alert">
                    {item.error}
                  </p>
                ) : !item.preview ? (
                  <progress
                    value={item.progress}
                    max={1}
                    aria-label={t('csv.upload', { file: item.file.name })}
                  />
                ) : null}
              </li>
            ))}
          </ul>

          {withoutFile.length > 0 && (
            <p className="field-hint">
              {t('reimport.withoutFile', {
                count: withoutFile.length,
                tables: withoutFile.join(', '),
              })}
            </p>
          )}
          {source.status === 'importing' && (
            <p className="field-hint" role="status">
              {t('reimport.importingNow')}
            </p>
          )}
          {submit.isError && (
            <p className="form-error" role="alert">
              {submit.error.message}
            </p>
          )}
          <div className="connect-actions">
            <Button variant="ghost" onClick={close}>
              {t('csv.cancel')}
            </Button>
            <Button
              type="submit"
              disabled={busy || submit.isPending || source.status === 'importing'}
            >
              {submit.isPending ? t('reimport.starting') : t('reimport.start')}
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

/** Each table's outcome, and the source's import as it goes on. */
function ReimportOutcome({
  source,
  started: { out, before },
  onClose,
}: {
  source: CsvSource;
  started: Started;
  onClose: () => void;
}) {
  const { t } = useTranslation('sources');
  // The source as it stands since: the answer's, until the record read again is as new.
  const current: Source =
    out.started && new Date(source.updated_at) >= new Date(out.source.updated_at)
      ? source
      : out.source;
  const live = new Map(
    current.kind === 'csv_upload'
      ? current.config.tables.map((table) => [table.table_name, table])
      : [],
  );
  const { status, last_error: lastError } = current;
  return (
    <div className="csv-upload csv-reimport">
      <p className="csv-reimport-status" data-status={out.started ? status : 'unchanged'}>
        {out.started && status === 'importing' && (
          <span className="activity-dot" aria-hidden="true" />
        )}
        <strong role="status">
          {!out.started
            ? t('reimport.status.nothing')
            : status === 'importing'
              ? t('reimport.status.importing')
              : status === 'failed'
                ? t('reimport.status.failed')
                : t('reimport.status.done')}
        </strong>
        {!out.started && out.knowledge_version != null && (
          <small>{t('reimport.knowledgeAligned', { version: out.knowledge_version })}</small>
        )}
      </p>
      {out.started && status === 'failed' && lastError && (
        <p className="form-error" role="alert">
          {jobError(lastError)}
        </p>
      )}
      <section className="csv-imports">
        <ul aria-label={t('reimport.outcomes')}>
          {out.tables.map((table) => {
            const now = live.get(table.table_name);
            const state =
              table.outcome === 'reimporting'
                ? (now?.status ?? 'importing')
                : table.outcome === 'refused'
                  ? 'failed'
                  : 'ready';
            const columns = Object.entries(table.columns);
            return (
              <li
                key={table.table_name}
                data-status={state}
                aria-label={table.table_name}
                data-outcome={table.outcome}
              >
                <span>
                  <code>{table.table_name}</code>
                  {table.outcome === 'reimporting' && (
                    <small>{t('reimport.changedCount', { count: columns.length })}</small>
                  )}
                </span>
                <span className="csv-import-status">
                  {table.outcome === 'reimporting'
                    ? t(`reimport.table.${state}`)
                    : t(`reimport.outcome.${table.outcome}`)}
                </span>
                {columns.length > 0 && (
                  <ul className="csv-reimport-columns" aria-label={t('reimport.changedColumns')}>
                    {columns.map(([name, planned]) => {
                      // A value further down may still keep a column as it was: the
                      // finished table's own type, once it is there.
                      const type =
                        (now?.status === 'ready' &&
                          now.spec.columns.find((column) => column.name === name)?.type) ||
                        planned;
                      const was = before[table.table_name]?.[name];
                      return (
                        <li key={name}>
                          <code>{name}</code>
                          {was && <span>{t(`csv.type.${was}`)}</span>}
                          {was && <ArrowRight size={12} aria-hidden="true" />}
                          <strong>{t(`csv.type.${type}`)}</strong>
                        </li>
                      );
                    })}
                  </ul>
                )}
                {table.reason && (
                  <p
                    className={
                      table.outcome === 'refused' ? 'csv-import-error' : 'csv-reimport-note'
                    }
                  >
                    {jobError(table.reason)}
                  </p>
                )}
                {table.outcome === 'reimporting' && now?.status === 'failed' && now.error && (
                  <p className="csv-import-error">{jobError(now.error)}</p>
                )}
              </li>
            );
          })}
        </ul>
      </section>
      <div className="connect-actions">
        <Button variant="secondary" onClick={onClose}>
          {t('reimport.close')}
        </Button>
      </div>
    </div>
  );
}
