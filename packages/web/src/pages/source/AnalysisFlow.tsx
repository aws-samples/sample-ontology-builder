import { X } from 'lucide-react';
import { LayoutGroup, motion } from 'motion/react';
import { useTranslation } from 'react-i18next';
import { spring } from '../../components/motion';
import type { AnalysisRun } from '../../lib/analyses';
import { FLOW_COLUMNS, flowOf } from '../../lib/analysis-flow';
import './analysis-flow.css';

/** Past this many tables, each is a square without its name (the name is its title). */
const NAMED_UP_TO = 48;

/**
 * Tables becoming knowledge: one square for each table of the source, in the column of how
 * far the analysis has taken it (lib/analysis-flow). As the run goes on a table moves
 * across, from the catalog to read, interpreted and into the knowledge, by the same shape
 * moving. What is in each column is a list with its count, for a screen reader too.
 */
export function AnalysisFlow({
  tables,
  run,
}: {
  /** The source's tables, as database.table. */
  tables: string[];
  run: AnalysisRun | undefined;
}) {
  const { t } = useTranslation('sources');
  const flow = flowOf(tables, run);
  const named = tables.length <= NAMED_UP_TO;
  return (
    <section className="analysis-flow" aria-label={t('analysis.flow.label')}>
      <p className="analysis-flow-key">{t('analysis.flow.key')}</p>
      <LayoutGroup>
        <div className="analysis-flow-columns" data-named={named || undefined}>
          {FLOW_COLUMNS.map((column) => {
            const here = flow.filter((f) => f.column === column);
            return (
              <div key={column} className="analysis-flow-column" data-column={column}>
                <h4 id={`flow-${column}`}>
                  {t(`analysis.flow.${column}`)} <span>{here.length}</span>
                </h4>
                <ul aria-labelledby={`flow-${column}`}>
                  {here.map((f) => {
                    const name = f.id.split('.').slice(1).join('.') || f.id;
                    const why = f.failed ? t(`analysis.tableStatus.${f.status ?? 'failed'}`) : '';
                    return (
                      <motion.li
                        key={f.id}
                        layout
                        layoutId={`flow-${f.id}`}
                        transition={spring.gentle}
                        data-failed={f.failed || undefined}
                        title={f.failed ? `${f.id} · ${why}` : f.id}
                        // Failed is said in words and a mark, never by its color alone; the
                        // reason is its name, and it can be reached to read it.
                        aria-label={f.failed ? `${name} · ${why}` : undefined}
                        tabIndex={f.failed ? 0 : undefined}
                      >
                        {f.failed && <X size={named ? 11 : 8} strokeWidth={3} aria-hidden="true" />}
                        {named ? (
                          <code>{name}</code>
                        ) : (
                          <span className="visually-hidden">{name}</span>
                        )}
                        {f.failed && named && (
                          <span className="analysis-flow-failed" aria-hidden="true">
                            {t('analysis.flow.failed')}
                          </span>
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
