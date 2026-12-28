import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Columns3, FileSpreadsheet, Upload, X } from 'lucide-react';
import { useState, type DragEvent, type FormEvent } from 'react';
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { Select } from '../../components/Select';
import {
  csvApi,
  type ColumnType,
  type CsvPreview,
  type CsvTableSpec,
  type Source,
} from '../../lib/sources';
import { keys } from '../../lib/query-keys';
import { SourceContextFields, NO_ATTACHMENT } from '../source/SourceContextFields';
import { useConnectionContext } from '../../lib/source-context';

const TYPES: ColumnType[] = [
  'string',
  'bigint',
  'decimal',
  'double',
  'date',
  'timestamp',
  'boolean',
];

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
  const [attachment, setAttachment] = useState(NO_ATTACHMENT);
  const connectionContext = useConnectionContext(projectId);
  const [dragging, setDragging] = useState(false);
  const [inspecting, setInspecting] = useState<string | null>(null);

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
  const inspected = items.find((item) => item.key === inspecting);
  const busy = items.some((item) => !item.preview && !item.error);
  const submit = useMutation({
    mutationFn: async () => {
      const tables = ready.map((item) => ({
        upload_id: item.preview!.upload_id,
        spec: item.spec!,
      }));
      if (source) return csvApi.addTables(projectId, source.id, tables);
      const draftId = await connectionContext(attachment.draftId, { name: name.trim(), tables });
      return csvApi.createSource(projectId, name.trim(), tables, draftId);
    },
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: keys.sources(projectId) });
      close();
      onSaved?.(saved.id);
    },
  });

  function close() {
    setItems([]);
    setName('');
    setAttachment(NO_ATTACHMENT);
    setInspecting(null);
    setDragging(false);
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
    <Dialog
      open={open}
      title={source ? t('detail.addFile') : t('csv.title')}
      onClose={close}
      wide
      className="file-upload-dialog"
    >
      <form className="csv-upload" onSubmit={onSubmit}>
        <p className="connect-intro">
          <FileSpreadsheet size={16} aria-hidden="true" />
          {t('csv.intro')}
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

        {items.length > 0 && (
          <p className="csv-files-head">
            {t('csv.files', { count: items.length, ready: ready.length })}
          </p>
        )}
        <ul className="csv-files">
          {items.map((item) => {
            return (
              <li key={item.key} className="csv-file" aria-label={item.file.name}>
                <div className="csv-file-row">
                  <FileSpreadsheet size={16} aria-hidden="true" />
                  <span className="csv-file-name">
                    <strong title={item.file.name}>{item.file.name}</strong>
                    {item.spec && item.preview && (
                      <small>
                        {t('csv.columnCount', { count: item.spec.columns.length })} ·{' '}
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
                {item.spec && (
                  <div className="file-output">
                    <div className="file-output-heading">
                      <label className="file-output-name">
                        <span>{t('csv.tableName')}</span>
                        <input
                          className="csv-table-name"
                          required
                          aria-label={t('csv.tableNameOf', { file: item.file.name })}
                          value={item.spec.table_name}
                          pattern="[a-z_][a-z0-9_]*"
                          title={t('csv.tableNamePattern')}
                          onChange={(event) =>
                            setSpec(item.key, { ...item.spec!, table_name: event.target.value })
                          }
                        />
                      </label>
                      <button
                        type="button"
                        className="csv-toggle"
                        aria-haspopup="dialog"
                        onClick={() => setInspecting(item.key)}
                      >
                        <Columns3 size={14} aria-hidden="true" />
                        {t('csv.showColumns')}
                      </button>
                    </div>
                  </div>
                )}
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
                ) : null}
              </li>
            );
          })}
        </ul>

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
        {!source && <SourceContextFields projectId={projectId} onChange={setAttachment} />}
        <div className="connect-actions">
          <Button variant="ghost" onClick={close}>
            {t('csv.cancel')}
          </Button>
          <Button
            type="submit"
            disabled={
              ready.length === 0 ||
              busy ||
              (!source && !name.trim()) ||
              submit.isPending ||
              !attachment.ready
            }
          >
            {submit.isPending
              ? t('detail.importing')
              : ready.length
                ? t('csv.importTables', { count: ready.length })
                : t('csv.import')}
          </Button>
        </div>
      </form>
      {inspected?.preview && inspected.spec && (
        <TableEditorDialog
          fileName={inspected.file.name}
          preview={inspected.preview}
          spec={inspected.spec}
          onClose={() => setInspecting(null)}
          onChange={(spec) => setSpec(inspected.key, spec)}
        />
      )}
    </Dialog>
  );
}

export function TableEditorDialog({
  fileName,
  onClose,
  ...editor
}: {
  fileName: string;
  onClose: () => void;
  preview: { delimiter: string; rows: (string | null)[][] };
  spec: CsvTableSpec;
  onChange: (spec: CsvTableSpec) => void;
  json?: boolean;
}) {
  const { t } = useTranslation('sources');
  return (
    <Dialog
      open
      title={t('csv.showColumns')}
      onClose={onClose}
      wide
      className="file-columns-dialog"
    >
      <div className="file-columns-content">
        <div className="file-columns-context">
          <strong>{editor.spec.table_name}</strong>
          <span>{fileName}</span>
          <span>{columnSummary(editor.spec, t)}</span>
        </div>
        <TableEditor {...editor} />
        <div className="connect-actions">
          <Button variant="secondary" onClick={onClose}>
            {t('csv.columnsDone')}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

export function TableEditor({
  preview,
  spec,
  onChange,
  json = false,
}: {
  preview: { delimiter: string; rows: (string | null)[][] };
  spec: CsvTableSpec;
  onChange: (spec: CsvTableSpec) => void;
  json?: boolean;
}) {
  const { t } = useTranslation('sources');
  const setColumn = (index: number, type: ColumnType) =>
    onChange({
      ...spec,
      columns: spec.columns.map((c, i) => (i === index ? { ...c, type } : c)),
    });
  const commaColumns = spec.columns
    .filter((_, index) =>
      preview.rows.some((row) =>
        /^[+-]?[1-9]\d{0,2}(,\d{3})+(\.\d+)?$/.test((row[index] ?? '').trim()),
      ),
    )
    .map((column) => column.source_name || column.name);
  return (
    <div className="csv-table-editor">
      {!json && commaColumns.length > 0 && (
        <p className="field-hint" role="note">
          {t('csv.commaAmounts', { columns: commaColumns.join(', ') })}
        </p>
      )}
      {!json && (
        <p className="field-hint">
          {t('csv.delimiter', {
            delimiter: preview.delimiter === '\t' ? t('csv.tab') : `"${preview.delimiter}"`,
          })}
        </p>
      )}
      <table className="csv-columns">
        <colgroup>
          <col style={{ width: '26%' }} />
          <col style={{ width: '24%' }} />
          <col style={{ width: '30%' }} />
          <col style={{ width: '20%' }} />
        </colgroup>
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
                <Select
                  aria-label={t('csv.columnType', { column: column.name })}
                  value={column.type}
                  disabled={
                    json &&
                    ['_record_id', '_parent_id', '_index', '_value_kind'].includes(column.name)
                  }
                  onChange={(event) => setColumn(index, event.target.value as ColumnType)}
                >
                  {TYPES.map((type) => (
                    <option key={type} value={type}>
                      {t(`csv.type.${type}`)}
                    </option>
                  ))}
                </Select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** "6 columns · integer 2 · text 2 · date 1": what a file's columns became, at a glance. */
export function columnSummary(spec: CsvTableSpec, t: TFunction<'sources'>): string {
  const counts = new Map<ColumnType, number>();
  for (const c of spec.columns) counts.set(c.type, (counts.get(c.type) ?? 0) + 1);
  const types = TYPES.filter((type) => counts.has(type)).map(
    (type) => `${t(`csv.type.${type}`)} ${counts.get(type)}`,
  );
  return [t('csv.columnCount', { count: spec.columns.length }), ...types].join(' · ');
}
