import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { conceptGraph } from '../../lib/concept-graph';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { KnowledgeInspector } from './KnowledgeInspector';
import { FocusMap } from './FocusMap';
import { KnowledgeMap } from './KnowledgeMap';
import type { Focus, KnowledgeScope, View } from './knowledge-focus';

/** Inspect the reviewed snapshot without leaving the review or replacing its draft. */
export function ReviewKnowledgeDialog({
  snapshot,
  initial,
  onClose,
}: {
  snapshot: KnowledgeSnapshot;
  initial: Focus;
  onClose: () => void;
}) {
  const { t } = useTranslation('review');
  const [history, setHistory] = useState<View[]>([
    {
      focus: initial,
      drill: initial.kind === 'table' ? { kind: 'table', id: initial.id } : null,
    },
  ]);
  const current = history[history.length - 1];
  const focusedTable =
    current.drill?.kind === 'table'
      ? snapshot.tables.find((table) => table.id === current.drill?.id)
      : undefined;
  const navigate = (focus: Focus, replace = false) =>
    setHistory((items) => [
      ...(replace ? items.slice(0, -1) : items),
      {
        focus,
        drill:
          focus.kind === 'table' ? { kind: 'table' as const, id: focus.id } : items.at(-1)!.drill,
      },
    ]);
  const overview = () =>
    setHistory((items) => [...items, { focus: { kind: 'list', list: 'tables' }, drill: null }]);
  const scope = useMemo(
    (): KnowledgeScope => ({
      snapshot,
      tables: snapshot.tables,
      joins: snapshot.joins,
      metrics: snapshot.metrics,
      concepts: conceptGraph(snapshot, snapshot.tables),
      documents: [],
      pending: [],
    }),
    [snapshot],
  );
  return (
    <Dialog open title={t('knowledgeDetail')} onClose={onClose} className="review-knowledge-dialog">
      <div className="review-knowledge-layout">
        <div className="review-knowledge-map">
          {focusedTable ? (
            <FocusMap
              key={focusedTable.id}
              table={focusedTable}
              tables={snapshot.tables}
              joins={snapshot.joins}
              focus={current.focus}
              words=""
              onFocus={navigate}
              onDrill={(id) => navigate({ kind: 'table', id, tab: 'columns' })}
              onOverview={overview}
              onBackground={() =>
                navigate({ kind: 'table', id: focusedTable.id, tab: 'overview' }, true)
              }
            />
          ) : (
            <KnowledgeMap
              tables={snapshot.tables}
              joins={snapshot.joins}
              metrics={snapshot.metrics}
              terms={snapshot.terms}
              focus={current.focus}
              highlight={null}
              onFocus={navigate}
              onDrill={(id) => navigate({ kind: 'table', id, tab: 'columns' })}
              onBackground={() => {}}
            />
          )}
        </div>
        <div className="review-knowledge-content">
          <KnowledgeInspector
            mode="tables"
            scope={scope}
            focus={current.focus}
            drill={current.drill}
            back={history.length > 1 ? t('knowledgeBack') : null}
            onBack={() => setHistory((items) => items.slice(0, -1))}
            onFocus={navigate}
            onDrill={(drill) =>
              setHistory((items) => [
                ...items,
                {
                  drill,
                  focus:
                    drill.kind === 'table'
                      ? { kind: 'table', id: drill.id, tab: 'columns' }
                      : { kind: 'concept', id: drill.id, tab: 'tables' },
                },
              ])
            }
          />
        </div>
      </div>
      <div className="review-knowledge-actions">
        <Button variant="secondary" onClick={onClose}>
          {t('returnToReview')}
        </Button>
      </div>
    </Dialog>
  );
}
