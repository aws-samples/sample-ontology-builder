import { Check, FileText, Info, LoaderCircle, Table2, X } from 'lucide-react';
import { LayoutGroup, motion } from 'motion/react';
import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { spring } from '../../components/motion';
import type { AnalysisRun } from '../../lib/analyses';
import type { CsvTable } from '../../lib/sources';
import { FLOW_COLUMNS, flowOf } from '../../lib/analysis-flow';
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

/**
 * Each column keeps the tables that have reached it, including those now further along.
 * The catalog remains the full inventory; failures are marked only at the stage reached.
 */
export function AnalysisFlow({
  tables,
  run,
  files,
  documents,
}: {
  /** The source's tables, as database.table. */
  tables: string[];
  run: AnalysisRun | undefined;
  files?: Pick<CsvTable, 'upload_id' | 'file_name' | 'status'>[];
  documents?: ReactNode;
}) {
  const { t } = useTranslation('sources');
  const flow = flowOf(tables, run);
  return (
    <section className="analysis-flow" aria-label={t('analysis.flow.label')}>
      <LayoutGroup>
        <div
          className="analysis-flow-columns"
          data-files={files !== undefined || undefined}
          style={{ ['--flow-columns' as string]: 4 + (files ? 1 : 0) + (documents ? 1 : 0) }}
        >
          {documents}
          {files && (
            <section
              className="analysis-flow-column"
              data-column="files"
              aria-label={t('analysis.files')}
            >
              <h4 id="flow-files">
                {t('stage.import')} <span className="analysis-flow-count">{files.length}</span>
              </h4>
              <ul aria-labelledby="flow-files">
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
                    title={file.file_name}
                  >
                    <FileText className="analysis-flow-table-icon" size={14} aria-hidden="true" />
                    <code>{file.file_name}</code>
                    {file.status === 'importing' ? (
                      <LoaderCircle
                        className="analysis-file-spinner"
                        size={14}
                        aria-label={t('detail.importing')}
                      />
                    ) : file.status === 'ready' ? (
                      <Check
                        className="analysis-flow-check"
                        size={13}
                        aria-label={t('detail.imported')}
                      />
                    ) : (
                      <X size={13} aria-label={t('detail.importFailed')} />
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}
          {FLOW_COLUMNS.map((column) => {
            const here = flow.filter(
              (f) => FLOW_COLUMNS.indexOf(f.column) >= FLOW_COLUMNS.indexOf(column),
            );
            return (
              <div key={column} className="analysis-flow-column" data-column={column}>
                <h4
                  id={`flow-${column}`}
                  aria-label={`${t(`analysis.flow.${column}`)} ${here.length}`}
                >
                  <span className="analysis-flow-label">
                    {t(`analysis.flow.${column}`)}
                    {column === 'catalog' && <FlowHelp />}
                  </span>
                  <span className="analysis-flow-count">{here.length}</span>
                </h4>
                <ul aria-labelledby={`flow-${column}`}>
                  {here.map((f) => {
                    const name = f.id.split('.').slice(1).join('.') || f.id;
                    const failed = f.failed && f.column === column;
                    const why = failed ? t(`analysis.tableStatus.${f.status ?? 'failed'}`) : '';
                    return (
                      <motion.li
                        key={f.id}
                        layout
                        layoutId={`flow-${column}-${f.id}`}
                        transition={spring.gentle}
                        data-failed={failed || undefined}
                        title={failed ? `${f.id} · ${why}` : f.id}
                        // Failed is said in words and a mark, never by its color alone; the
                        // reason is its name, and it can be reached to read it.
                        aria-label={failed ? `${name} · ${why}` : undefined}
                        tabIndex={failed ? 0 : undefined}
                      >
                        <Table2 className="analysis-flow-table-icon" size={14} aria-hidden="true" />
                        <code>{name}</code>
                        {failed ? (
                          <>
                            <X size={12} aria-hidden="true" />
                            <span className="analysis-flow-failed" aria-hidden="true">
                              {t('analysis.flow.failed')}
                            </span>
                          </>
                        ) : (
                          column !== 'catalog' && (
                            <Check className="analysis-flow-check" size={13} aria-hidden="true" />
                          )
                        )}
                      </motion.li>
                    );
                  })}
                </ul>
              </div>
            );
          })}
        </div>
      </LayoutGroup>
    </section>
  );
}
