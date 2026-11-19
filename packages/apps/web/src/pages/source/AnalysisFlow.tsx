import {
  Check,
  ChevronLeft,
  ChevronRight,
  FileText,
  Info,
  LoaderCircle,
  Search,
  Table2,
  X,
} from 'lucide-react';
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { AnalysisRun } from '../../lib/analyses';
import type { CsvTable } from '../../lib/sources';
import { FLOW_COLUMNS, flowOf, type FlowColumn } from '../../lib/analysis-flow';
import './analysis-flow.css';

function FlowHelp() {
  const { t } = useTranslation('sources');
  const id = useId();
  const [open, setOpen] = useState(false);
  return (
    <span
      className="analysis-flow-help"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={(event) => {
        if (!event.currentTarget.contains(document.activeElement)) setOpen(false);
      }}
      onFocus={() => setOpen(true)}
      onBlur={() => setOpen(false)}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && open) {
          event.preventDefault();
          event.stopPropagation();
          setOpen(false);
        }
      }}
    >
      <button
        type="button"
        aria-label={t('analysis.flow.help')}
        aria-describedby={open ? id : undefined}
        onClick={() => setOpen(true)}
      >
        <Info size={15} aria-hidden="true" />
      </button>
      {open && (
        <span id={id} role="tooltip">
          {t('analysis.flow.key')}
        </span>
      )}
    </span>
  );
}

/** Step counts stay cumulative, while one searchable list shows each table once. */
export function AnalysisFlow({
  tables,
  run,
  files,
  documents,
  onOpenTable,
}: {
  tables: string[];
  run: AnalysisRun | undefined;
  files?: Pick<CsvTable, 'upload_id' | 'file_name' | 'status'>[];
  documents?: ReactNode;
  /** Given, each table opens (by its `database.table`) where its columns and sample are. */
  onOpenTable?: (id: string) => void;
}) {
  const { t } = useTranslation('sources');
  const id = useId();
  const [column, setColumn] = useState<FlowColumn>('catalog');
  const [search, setSearch] = useState('');
  const [failedOnly, setFailedOnly] = useState(false);
  const [page, setPage] = useState(0);
  const flow = flowOf(tables, run);
  const counts = Object.fromEntries(
    FLOW_COLUMNS.map((step) => [
      step,
      flow.filter((f) => FLOW_COLUMNS.indexOf(f.column) >= FLOW_COLUMNS.indexOf(step)).length,
    ]),
  );
  const shown = flow.filter(
    (f) =>
      FLOW_COLUMNS.indexOf(f.column) >= FLOW_COLUMNS.indexOf(column) &&
      (!failedOnly || f.failed) &&
      f.id.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()),
  );
  // Every table of one database: its name is said once, in the header, not on each row.
  const shared = sharedDatabase(flow.map((f) => f.id));
  const pages = Math.max(1, Math.ceil(shown.length / 50));
  const at = Math.min(page, pages - 1);
  return (
    <section className="analysis-flow analysis-flow-browser" aria-label={t('analysis.flow.label')}>
      {(documents || files) && (
        <div className="analysis-flow-attachments">
          {documents}
          {files && (
            <section
              className="analysis-flow-column"
              data-column="files"
              aria-label={t('analysis.files')}
            >
              <h4 id={`${id}-files`}>
                {t('stage.import')} <span className="analysis-flow-count">{files.length}</span>
              </h4>
              <ul aria-labelledby={`${id}-files`}>
                {files.map((file) => (
                  <li
                    key={file.upload_id}
                    data-state={
                      file.status === 'importing'
                        ? 'active'
                        : file.status === 'ready'
                          ? 'done'
                          : 'failed'
                    }
                    data-failed={file.status === 'failed' || undefined}
                  >
                    <FileText size={14} aria-hidden="true" />
                    <code>{file.file_name}</code>
                    {file.status === 'importing' ? (
                      <LoaderCircle
                        className="analysis-file-spinner"
                        size={14}
                        aria-label={t('detail.importing')}
                      />
                    ) : file.status === 'ready' ? (
                      <Check size={14} aria-label={t('detail.imported')} />
                    ) : (
                      <X size={14} aria-label={t('detail.importFailed')} />
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
      <div className="analysis-table-browser">
        <div className="analysis-flow-filters" role="group" aria-label={t('analysis.flow.label')}>
          {FLOW_COLUMNS.map((step) => (
            <button
              type="button"
              key={step}
              aria-pressed={step === column}
              onClick={() => {
                setColumn(step);
                setPage(0);
              }}
            >
              {t(`analysis.flow.${step}`)}{' '}
              <span className="analysis-flow-count">{counts[step]}</span>
            </button>
          ))}
          <FlowHelp />
        </div>
        <div className="analysis-table-tools">
          <label className="analysis-table-search">
            <Search size={15} aria-hidden="true" />
            <input
              type="search"
              value={search}
              placeholder={t('analysis.flow.search')}
              aria-label={t('analysis.flow.search')}
              onChange={(event) => {
                setSearch(event.target.value);
                setPage(0);
              }}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={failedOnly}
              onChange={(event) => {
                setFailedOnly(event.target.checked);
                if (event.target.checked) setColumn('catalog');
                setPage(0);
              }}
            />
            {t('analysis.flow.needsAttention', { count: flow.filter((f) => f.failed).length })}
          </label>
        </div>
        <ul className="analysis-table-list" aria-label={t(`analysis.flow.${column}`)}>
          {shown.slice(at * 50, (at + 1) * 50).map((f) => {
            // A failed table says why in its name, where it is reached (its row or its button).
            const named = f.failed
              ? `${f.id} · ${t(`analysis.tableStatus.${f.status ?? 'failed'}`)}`
              : undefined;
            const row = (
              <>
                <Table2 size={15} aria-hidden="true" />
                <code title={f.id}>{f.id.slice(shared.length)}</code>
                <span className="analysis-table-state">
                  {f.failed ? (
                    <>
                      <X size={13} aria-hidden="true" />
                      {t(`analysis.tableStatus.${f.status ?? 'failed'}`)}
                    </>
                  ) : (
                    <>
                      {f.column !== 'catalog' && <Check size={13} aria-hidden="true" />}
                      {t(`analysis.flow.${f.column}`)}
                    </>
                  )}
                </span>
              </>
            );
            return (
              <li
                key={f.id}
                data-failed={f.failed || undefined}
                tabIndex={f.failed && !onOpenTable ? 0 : undefined}
                aria-label={named}
              >
                {onOpenTable ? (
                  <button
                    type="button"
                    className="analysis-table-open"
                    aria-label={named}
                    title={t('analysis.flow.openTable')}
                    onClick={() => onOpenTable(f.id)}
                  >
                    {row}
                    <ChevronRight size={14} className="analysis-table-go" aria-hidden="true" />
                  </button>
                ) : (
                  row
                )}
              </li>
            );
          })}
        </ul>
        {!shown.length && <p className="field-hint">{t('analysis.flow.noMatches')}</p>}
        <nav className="analysis-table-pages" aria-label={t('analysis.flow.pages')}>
          <span>
            {t('analysis.flow.range', {
              from: shown.length ? at * 50 + 1 : 0,
              to: Math.min((at + 1) * 50, shown.length),
              count: shown.length,
            })}
          </span>
          {pages > 1 && (
            <>
              <button
                type="button"
                disabled={at === 0}
                aria-label={t('analysis.flow.previous')}
                onClick={() => setPage(at - 1)}
              >
                <ChevronLeft size={16} />
              </button>
              <button
                type="button"
                disabled={at + 1 === pages}
                aria-label={t('analysis.flow.next')}
                onClick={() => setPage(at + 1)}
              >
                <ChevronRight size={16} />
              </button>
            </>
          )}
        </nav>
      </div>
    </section>
  );
}

/** The `database.` all of `ids` begin with, or "" when they are of several databases. */
export function sharedDatabase(ids: string[]): string {
  const first = ids[0];
  const dot = first?.indexOf('.') ?? -1;
  if (!first || dot <= 0) return '';
  const prefix = first.slice(0, dot + 1);
  return ids.every((id) => id.startsWith(prefix) && id.length > prefix.length) ? prefix : '';
}
