import { useMutation, useQueryClient } from '@tanstack/react-query';
import { FileSpreadsheet, Upload, X } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import {
  csvApi,
  type ColumnType,
  type CsvPreview,
  type CsvTableSpec,
  type Source,
} from '../../lib/sources';

const TYPES: ColumnType[] = ['string', 'bigint', 'double', 'date', 'timestamp', 'boolean'];

type Item = {
  key: string;
  file: File;
  progress: number;
  preview?: CsvPreview;
  spec?: CsvTableSpec;
  error?: string;
};

const ACCEPT = '.csv,.tsv,.txt,text/csv,text/tab-separated-values';

/**
 * Upload CSV files and confirm each as a table. With `source` the files are added
 * to that source; otherwise they become a new source.
 */
export function CsvUploadDialog({
  projectId,
  source,
  open,
  onClose,
  onSaved,
}: {
  projectId: string;
  source?: Source;
  open: boolean;
  onClose: () => void;
  /** Files were accepted for import into this source. */
  onSaved?: (sourceId: string) => void;
}) {
  const { t } = useTranslation('sources');
  const queryClient = useQueryClient();
  const [items, setItems] = useState<Item[]>([]);
  const [name, setName] = useState('');

  const update = (key: string, change: Partial<Item>) =>
    setItems((current) =>
      current.map((item) => (item.key === key ? { ...item, ...change } : item)),
    );

  async function addFiles(files: FileList | null) {
    const added = Array.from(files ?? []).map((file) => ({
      key: `${file.name}-${file.size}-${crypto.randomUUID()}`,
      file,
      progress: 0,
    }));
    setItems((current) => [...current, ...added]);
    await Promise.all(
      added.map(async (item) => {
        try {
          const preview = await csvApi.upload(projectId, item.file, (progress) =>
            update(item.key, { progress }),
          );
          update(item.key, { preview, spec: preview.spec, progress: 1 });
        } catch (error) {
          update(item.key, { error: (error as Error).message });
        }
      }),
    );
  }

  const ready = items.filter((item) => item.preview && item.spec);
  const busy = items.some((item) => !item.preview && !item.error);
  const submit = useMutation({
    mutationFn: () => {
      const tables = ready.map((item) => ({
        upload_id: item.preview!.upload_id,
        spec: item.spec!,
      }));
      return source
        ? csvApi.addTables(projectId, source.id, tables)
        : csvApi.createSource(projectId, name.trim(), tables);
    },
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: ['sources', projectId] });
      close();
      onSaved?.(saved.id);
    },
  });

  function close() {
    setItems([]);
    setName('');
    submit.reset();
    onClose();
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    submit.mutate();
  }

  function setSpec(key: string, spec: CsvTableSpec) {
    update(key, { spec });
  }

  return (
    <Dialog open={open} title={source ? t('detail.addFile') : t('csv.title')} onClose={close} wide>
      <form className="csv-upload" onSubmit={onSubmit}>
        <p className="connect-intro">
          <FileSpreadsheet size={16} aria-hidden="true" />
          {t('csv.intro')}
        </p>

        <label className="csv-drop">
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

        {items.map((item) => (
          <section key={item.key} className="csv-file" aria-label={item.file.name}>
            <header>
              <strong>{item.file.name}</strong>
              <button
                type="button"
                className="csv-remove"
                aria-label={t('csv.remove', { file: item.file.name })}
                onClick={() => setItems((current) => current.filter((i) => i.key !== item.key))}
              >
                <X size={15} aria-hidden="true" />
              </button>
            </header>
            {item.error ? (
              <p className="form-error" role="alert">
                {item.error}
              </p>
            ) : !item.preview || !item.spec ? (
              <progress
                value={item.progress}
                max={1}
                aria-label={t('csv.upload', { file: item.file.name })}
              />
            ) : (
              <TableEditor
                preview={item.preview}
                spec={item.spec}
                onChange={(spec) => setSpec(item.key, spec)}
              />
            )}
          </section>
        ))}

        {!source && (
          <label className="field">
            {t('csv.sourceName')}
            <input
              required
              maxLength={80}
              placeholder={t('csv.sourceNamePlaceholder')}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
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
            disabled={ready.length === 0 || busy || (!source && !name.trim()) || submit.isPending}
          >
            {submit.isPending
              ? t('detail.importing')
              : t('csv.importTables', { count: ready.length })}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function TableEditor({
  preview,
  spec,
  onChange,
}: {
  preview: CsvPreview;
  spec: CsvTableSpec;
  onChange: (spec: CsvTableSpec) => void;
}) {
  const { t } = useTranslation('sources');
  const setColumn = (index: number, type: ColumnType) =>
    onChange({
      ...spec,
      columns: spec.columns.map((c, i) => (i === index ? { ...c, type } : c)),
    });
  return (
    <div className="csv-table-editor">
      <div className="csv-meta">
        <label className="field">
          {t('csv.tableName')}
          <input
            value={spec.table_name}
            pattern="[a-z_][a-z0-9_]*"
            title={t('csv.tableNamePattern')}
            onChange={(event) => onChange({ ...spec, table_name: event.target.value })}
          />
        </label>
        <span className="field-hint">
          {preview.encoding === 'cp949' ? 'CP949' : 'UTF-8'} ·{' '}
          {t('csv.delimiter', {
            delimiter: preview.delimiter === '\t' ? t('csv.tab') : `"${preview.delimiter}"`,
          })}
        </span>
      </div>
      <table className="csv-columns">
        <thead>
          <tr>
            <th>{t('detail.column')}</th>
            <th>{t('csv.sourceColumn')}</th>
            <th>{t('csv.example')}</th>
            <th>{t('detail.type')}</th>
          </tr>
        </thead>
        <tbody>
          {spec.columns.map((column, index) => (
            <tr key={column.name}>
              <td>
                <code>{column.name}</code>
              </td>
              <td>{column.source_name}</td>
              <td className="csv-sample">
                {preview.rows
                  .map((row) => row[index])
                  .filter(Boolean)
                  .slice(0, 2)
                  .join(', ')}
              </td>
              <td>
                <select
                  aria-label={t('csv.columnType', { column: column.name })}
                  value={column.type}
                  onChange={(event) => setColumn(index, event.target.value as ColumnType)}
                >
                  {TYPES.map((type) => (
                    <option key={type} value={type}>
                      {t(`csv.type.${type}`)}
                    </option>
                  ))}
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
