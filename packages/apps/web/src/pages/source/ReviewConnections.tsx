import { Box, Network } from 'lucide-react';
import { lazy, Suspense, useCallback, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { LoaderMark } from '../../components/LoaderMark';
import { tableTitle, type KnowledgeSnapshot } from '../../lib/knowledge';
import { GraphGlance } from '../project/GraphGlance';
import type { Go } from './KnowledgeLists';

const Diorama = lazy(() => import('./KnowledgeDiorama'));

/** A small, factual view of the knowledge around the decision; the model opens on demand. */
export function ReviewConnections({
  snapshot,
  tables,
  onFocus,
}: {
  snapshot: KnowledgeSnapshot;
  tables: string[];
  onFocus?: Go;
}) {
  const { t } = useTranslation('review');
  const [model, setModel] = useState(false);
  const [ready, setReady] = useState(false);
  const modelReady = useCallback(() => setReady(true), []);
  const signature = tables.join('|');
  const trace = useMemo(() => new Set(signature.split('|').filter(Boolean)), [signature]);
  const connected = useMemo(() => {
    const ids = new Set(trace);
    for (const join of snapshot.joins) {
      if (trace.has(join.child_table) || trace.has(join.parent_table)) {
        ids.add(join.child_table);
        ids.add(join.parent_table);
      }
    }
    return snapshot.tables.filter((table) => ids.has(table.id));
  }, [snapshot, trace]);
  const joins = useMemo(
    () =>
      snapshot.joins.filter(
        (j) =>
          connected.some((t) => t.id === j.child_table) &&
          connected.some((t) => t.id === j.parent_table),
      ),
    [snapshot.joins, connected],
  );
  const metrics = useMemo(
    () => snapshot.metrics.filter((m) => connected.some((t) => t.id === m.table)),
    [snapshot.metrics, connected],
  );
  const concepts = useMemo(() => snapshot.concepts ?? [], [snapshot.concepts]);
  return (
    <section className="review-connections" aria-label={t('connections')}>
      <div className="review-connections-glance">
        <GraphGlance snapshot={snapshot} tracing={trace} />
      </div>
      <div>
        <strong>
          <Network size={14} />
          {t('connections')}
        </strong>
        <p>{t('connectedTables', { count: connected.length })}</p>
        <div className="review-connected-names">
          {connected.slice(0, 4).map((table) =>
            onFocus ? (
              <button
                type="button"
                key={table.id}
                onClick={() => onFocus({ kind: 'table', id: table.id })}
              >
                {tableTitle(table)}
              </button>
            ) : (
              <span key={table.id}>{tableTitle(table)}</span>
            ),
          )}
        </div>
        <button
          type="button"
          className="review-model-open"
          onClick={() => {
            setReady(false);
            setModel(true);
          }}
        >
          <Box size={14} />
          {t('model')}
        </button>
      </div>
      <Dialog
        open={model}
        title={t('connections')}
        onClose={() => setModel(false)}
        className="review-model-dialog"
      >
        {model && (
          <div className="review-model-scene" aria-busy={!ready}>
            <div className="review-model-content" data-ready={ready} inert={!ready}>
              <Suspense fallback={null}>
                <Diorama
                  tables={connected}
                  joins={joins}
                  metrics={metrics}
                  concepts={concepts}
                  waiting={{ concepts: 0, proposals: 0 }}
                  onReady={modelReady}
                  onTable={(id) => {
                    setModel(false);
                    onFocus?.({ kind: 'table', id });
                  }}
                />
              </Suspense>
            </div>
            {!ready && (
              <div className="review-model-loading" role="status">
                <LoaderMark />
                <span>{t('loadingConnections')}</span>
              </div>
            )}
          </div>
        )}
      </Dialog>
    </section>
  );
}
