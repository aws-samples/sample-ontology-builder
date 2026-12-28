import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Columns3, FileSpreadsheet, Upload, X } from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { fileApi, type FilePreview, type Source } from '../../lib/sources';
import { keys } from '../../lib/query-keys';
import { useChangeObserver } from '../../lib/useRealtime';
import { TableEditorDialog } from './CsvUploadDialog';
import { SourceContextFields, NO_ATTACHMENT } from '../source/SourceContextFields';
import { useConnectionContext, useContextCapabilities } from '../../lib/source-context';

type Item = {
  key: string;
  file: File;
  progress: number;
  stage?: FilePreview['status'];
  preview?: FilePreview;
  error?: string;
};

/** One file may produce a parent and several child tables; they are imported together. */
export function FileUploadDialog({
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
  onSaved?: (sourceId: string) => void;
}) {
  const { t } = useTranslation('sources');
  const cache = useQueryClient();
  const contextOptions = useContextCapabilities(projectId, open);
  // A JSON file's preparation is read again when its upload record changes.
  const observe = useChangeObserver();
  const connectionContext = useConnectionContext(projectId);
  const [items, setItems] = useState<Item[]>([]);
  const [name, setName] = useState('');
  const [attachment, setAttachment] = useState(NO_ATTACHMENT);
  const [inspecting, setInspecting] = useState<{ key: string; index: number } | null>(null);
  const controllers = useRef(new Map<string, AbortController>());
  useEffect(() => {
    const active = controllers.current;
    return () => {
      for (const controller of active.values()) controller.abort();
    };
  }, []);
  const update = (key: string, change: Partial<Item>) =>
    setItems((current) =>
      current.map((item) => (item.key === key ? { ...item, ...change } : item)),
    );
  async function addFiles(files: FileList | null) {
    const added = Array.from(files ?? []).map((file) => ({
      file,
      key: crypto.randomUUID(),
      progress: 0,
    }));
    for (const item of added) controllers.current.set(item.key, new AbortController());
    setItems((current) => [...current, ...added]);
    const uploadOne = async (item: (typeof added)[number]) => {
      const controller = controllers.current.get(item.key);
      if (!controller || controller.signal.aborted) return;
      try {
        const preview = await fileApi.upload(
          projectId,
          item.file,
          (progress) => update(item.key, { progress }),
          (stage) => update(item.key, { stage }),
          controller.signal,
          contextOptions.data?.enabled
            ? { relative_path: item.file.webkitRelativePath || item.file.name }
            : undefined,
          observe,
        );
        if (!controller.signal.aborted)
          setItems((current) => {
            const occupied = new Set([
              ...(source && (source.kind === 'file_upload' || source.kind === 'csv_upload')
                ? source.config.tables.map((table) => table.table_name)
                : []),
              ...current
                .filter((other) => other.key !== item.key)
                .flatMap(
                  (other) => other.preview?.tables.map((table) => table.spec.table_name) ?? [],
                ),
            ]);
            const tables = preview.tables.map((table) => {
              const original = table.spec.table_name;
              let name = original;
              for (let suffix = 2; occupied.has(name); suffix++)
                name = `${original.slice(0, 118)}_${suffix}`;
              occupied.add(name);
              return { ...table, spec: { ...table.spec, table_name: name } };
            });
            return current.map((other) =>
              other.key === item.key
                ? { ...other, preview: { ...preview, tables }, progress: 1, stage: 'ready' }
                : other,
            );
          });
      } catch (error) {
        if (!controller.signal.aborted) update(item.key, { error: (error as Error).message });
      } finally {
        controllers.current.delete(item.key);
      }
    };
    for (let start = 0; start < added.length; start += 4) {
      await Promise.all(added.slice(start, start + 4).map(uploadOne));
    }
  }
  const ready = items.filter((item) => item.preview);
  const inspectedItem = items.find((item) => item.key === inspecting?.key);
  const inspectedTable = inspectedItem?.preview?.tables[inspecting?.index ?? -1];
  const busy = items.some((item) => !item.preview && !item.error);
  const tableCount = ready.reduce((count, item) => count + item.preview!.tables.length, 0);
  const submit = useMutation({
    mutationFn: async () => {
      const tables = ready.flatMap(({ preview }) =>
        preview!.tables.map((table) => ({
          upload_id: preview!.upload_id,
          spec: table.spec,
          json_input: table.json_input,
        })),
      );
      if (source) return fileApi.addTables(projectId, source.id, tables);
      const draftId = await connectionContext(attachment.draftId, { name: name.trim(), tables });
      return fileApi.createSource(projectId, name.trim(), tables, draftId);
    },
    onSuccess: async (saved) => {
      await cache.invalidateQueries({ queryKey: keys.sources(projectId) });
      close();
      onSaved?.(saved.id);
    },
  });
  function close() {
    for (const controller of controllers.current.values()) controller.abort();
    controllers.current.clear();
    setItems([]);
    setName('');
    setAttachment(NO_ATTACHMENT);
    setInspecting(null);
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
      title={source ? t('detail.addFile') : t('files.title')}
      onClose={close}
      wide
      className="file-upload-dialog"
    >
      <form className="csv-upload" onSubmit={onSubmit}>
        <p className="connect-intro">
          <FileSpreadsheet size={16} aria-hidden="true" />
          {t('files.intro')}
        </p>
        <label
          className="csv-drop"
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => {
            event.preventDefault();
            void addFiles(event.dataTransfer.files);
          }}
        >
          <Upload size={20} aria-hidden="true" />
          <span>{t('files.choose')}</span>
          <input
            type="file"
            multiple
            className="visually-hidden"
            accept=".csv,.tsv,.txt,.json,.jsonl,.ndjson,.gz"
            onChange={(event) => {
              void addFiles(event.target.files);
              event.target.value = '';
            }}
          />
        </label>
        {!!items.length && (
          <p className="csv-files-head">
            {t('csv.files', { count: items.length, ready: ready.length })}
          </p>
        )}
        <ul className="csv-files">
          {items.map((item) => (
            <li key={item.key} className="csv-file" aria-label={item.file.name}>
              <div className="csv-file-row">
                <FileSpreadsheet size={16} aria-hidden="true" />
                <span className="csv-file-name">
                  <strong title={item.file.name}>{item.file.name}</strong>
                  {item.preview && (
                    <small>
                      {t('summary.tables', { count: item.preview.tables.length })} ·{' '}
                      {item.preview.format.toUpperCase()}
                    </small>
                  )}
                </span>
                <button
                  type="button"
                  className="csv-remove"
                  aria-label={t('csv.remove', { file: item.file.name })}
                  onClick={() => {
                    controllers.current.get(item.key)?.abort();
                    setItems((current) => current.filter((x) => x.key !== item.key));
                  }}
                >
                  <X size={15} aria-hidden="true" />
                </button>
              </div>
              {item.error ? (
                <p role="alert" className="form-error">
                  {item.error}
                </p>
              ) : !item.preview ? (
                item.stage ? (
                  <p role="status">{t('files.preparing')}</p>
                ) : (
                  <progress
                    value={item.progress}
                    max={1}
                    aria-label={t('csv.upload', { file: item.file.name })}
                  />
                )
              ) : (
                item.preview.tables.map((table, index) => {
                  const key = `${item.key}:${index}`;
                  const parent = item.preview!.tables.find(
                    (other) => other.json_input?.table_key === table.parent_key,
                  );
                  return (
                    <div
                      key={key}
                      className="file-output"
                      data-child={Boolean(parent) || undefined}
                    >
                      <div className="file-output-heading">
                        <label className="file-output-name">
                          <span>{t('csv.tableName')}</span>
                          <input
                            className="csv-table-name"
                            required
                            aria-label={t('csv.tableNameOf', { file: table.spec.table_name })}
                            value={table.spec.table_name}
                            pattern="[a-z_][a-z0-9_]*"
                            title={table.spec.table_name}
                            onChange={(event) =>
                              update(item.key, {
                                preview: {
                                  ...item.preview!,
                                  tables: item.preview!.tables.map((old, i) =>
                                    i === index
                                      ? {
                                          ...old,
                                          spec: { ...old.spec, table_name: event.target.value },
                                        }
                                      : old,
                                  ),
                                },
                              })
                            }
                          />
                        </label>
                        <button
                          type="button"
                          className="csv-toggle"
                          aria-haspopup="dialog"
                          onClick={() => setInspecting({ key: item.key, index })}
                        >
                          <Columns3 size={14} aria-hidden="true" />
                          {t('csv.showColumns')}
                        </button>
                      </div>
                      <p className="file-output-meta">
                        <span>{t('csv.columnCount', { count: table.spec.columns.length })}</span>
                        {table.row_count !== null && (
                          <span>{t('files.rows', { count: table.row_count })}</span>
                        )}
                      </p>
                      {parent && (
                        <p className="file-output-parent">
                          {t('files.childOf', { table: parent.spec.table_name })}
                        </p>
                      )}
                    </div>
                  );
                })
              )}
            </li>
          ))}
        </ul>
        {!source && (
          <label className="field">
            {t('csv.sourceName')}
            <input
              required
              maxLength={80}
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder={t('csv.sourceNamePlaceholder')}
            />
          </label>
        )}
        {submit.isError && (
          <p role="alert" className="form-error">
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
              !tableCount ||
              busy ||
              (!source && !name.trim()) ||
              submit.isPending ||
              !attachment.ready
            }
          >
            {submit.isPending
              ? t('detail.importing')
              : tableCount
                ? t('csv.importTables', { count: tableCount })
                : t('csv.import')}
          </Button>
        </div>
      </form>
      {inspectedItem?.preview && inspectedTable && inspecting && (
        <TableEditorDialog
          fileName={inspectedItem.file.name}
          json={inspectedItem.preview.format === 'json'}
          preview={{ rows: inspectedTable.rows, delimiter: inspectedItem.preview.delimiter }}
          spec={inspectedTable.spec}
          onClose={() => setInspecting(null)}
          onChange={(spec) =>
            update(inspectedItem.key, {
              preview: {
                ...inspectedItem.preview!,
                tables: inspectedItem.preview!.tables.map((old, i) =>
                  i === inspecting.index ? { ...old, spec } : old,
                ),
              },
            })
          }
        />
      )}
    </Dialog>
  );
}
