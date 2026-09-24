import { useQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';
import { useMemo, useState } from 'react';
import { knowledgeApi, tableTitle, type TableKnowledge } from '../../lib/knowledge';
import { FocusMap } from './FocusMap';
import {
  LIST_TITLE,
  type Focus,
  type KnowledgeScope,
  type ListKind,
  type View,
} from './knowledge-focus';
import { KnowledgeInspector } from './KnowledgeInspector';
import { listCount } from './KnowledgeLists';
import { KnowledgeMap } from './KnowledgeMap';

const dateTime = new Intl.DateTimeFormat('ko', { dateStyle: 'medium', timeStyle: 'short' });

export function useKnowledge(projectId: string) {
  return useQuery({
    queryKey: ['knowledge', projectId],
    queryFn: () => knowledgeApi.active(projectId),
    retry: false,
  });
}

const CHIPS: ListKind[] = ['tables', 'joins', 'metrics', 'codes', 'terms', 'proposals'];

/** What going back to a view returns to, in words. */
function describe(view: View, scope: KnowledgeScope): string {
  const title = (id: string) => {
    const table = scope.snapshot.tables.find((t) => t.id === id);
    return table ? tableTitle(table) : id;
  };
  const { focus, drill } = view;
  if (!focus) return drill ? `${title(drill)} 컬럼` : '지식 요약';
  if (focus.kind === 'list') return LIST_TITLE[focus.list];
  if (focus.kind === 'table') return title(focus.id);
  const join = scope.snapshot.joins.find((j) => j.id === focus.id);
  return join ? `${title(join.child_table)} → ${title(join.parent_table)}` : '조인';
}

/**
 * What the analysis learned, as a map and in words: one source, or the whole project.
 * A click opens something on the right; a second click drills the map into its columns.
 * Each step is kept, so going back retraces them.
 */
export function KnowledgeView({ projectId, sourceId }: { projectId: string; sourceId?: string }) {
  const knowledge = useKnowledge(projectId);
  const [history, setHistory] = useState<View[]>([{ focus: null, drill: null }]);
  const [search, setSearch] = useState('');
  const scope = useMemo((): KnowledgeScope | null => {
    const snapshot = knowledge.data?.snapshot;
    if (!snapshot) return null;
    const tables = snapshot.tables.filter((t) => !sourceId || t.source_id === sourceId);
    const ids = new Set(tables.map((t) => t.id));
    const joins = snapshot.joins.filter((j) => ids.has(j.child_table) && ids.has(j.parent_table));
    const metrics = snapshot.metrics.filter((m) => ids.has(m.table));
    return { snapshot, tables, joins, metrics };
  }, [knowledge.data, sourceId]);

  if (knowledge.isPending) return <p className="page-status">지식을 불러오는 중</p>;
  if (knowledge.isError || !scope) {
    return (
      <p className="sources-empty-copy">분석이 끝나 지식이 반영되면 여기에 지도가 나타납니다.</p>
    );
  }
  if (!scope.tables.length) {
    return (
      <p className="sources-empty-copy">이 소스의 테이블은 아직 지식에 반영되지 않았습니다.</p>
    );
  }
  const words = search.trim().toLocaleLowerCase('ko');
  const highlight = words
    ? new Set(
        scope.tables
          .filter((t) =>
            [t.label, t.name, t.description, ...t.columns.map((c) => `${c.label} ${c.name}`)]
              .join(' ')
              .toLocaleLowerCase('ko')
              .includes(words),
          )
          .map((t) => t.id),
      )
    : null;
  const { version } = knowledge.data;
  const view = history[history.length - 1];
  const drilled: TableKnowledge | undefined = view.drill
    ? scope.tables.find((t) => t.id === view.drill)
    : undefined;

  const go = (next: View, replace = false) =>
    setHistory((steps) => [...(replace ? steps.slice(0, -1) : steps), next].slice(-40));
  const focusOn = (focus: Focus, replace = false) => {
    // Drilled in, the map follows what is opened; a column opened anywhere is shown on it.
    let drill = view.drill;
    if (focus.kind === 'table' && (drill || (focus.tab === 'columns' && focus.item))) {
      drill = focus.id;
    }
    if (focus.kind === 'join' && drill) {
      const join = scope.joins.find((j) => j.id === focus.id);
      if (join && join.child_table !== drill && join.parent_table !== drill) {
        drill = join.child_table;
      }
    }
    go({ focus, drill }, replace);
  };
  const drillInto = (table: string, focus?: Focus) => {
    const tab = view.focus?.kind === 'table' ? view.focus.tab : undefined;
    go({ focus: focus ?? { kind: 'table', id: table, tab }, drill: table });
  };
  const clear = () => {
    if (drilled) {
      if (view.focus?.kind !== 'table' || view.focus.id !== drilled.id || view.focus.item) {
        go({ focus: { kind: 'table', id: drilled.id }, drill: drilled.id });
      }
    } else if (view.focus) {
      go({ focus: null, drill: null });
    }
  };
  const openList = (list: ListKind) =>
    view.focus?.kind === 'list' && view.focus.list === list
      ? go({ focus: null, drill: view.drill })
      : go({ focus: { kind: 'list', list }, drill: view.drill });

  return (
    <div className="knowledge-view">
      <div className="knowledge-summary">
        {CHIPS.map((list) => {
          const count = listCount(list, scope);
          if (list === 'proposals' && !count) return null;
          return (
            <button
              key={list}
              type="button"
              className="summary-chip"
              data-list={list}
              data-some={count > 0}
              aria-pressed={view.focus?.kind === 'list' && view.focus.list === list}
              onClick={() => openList(list)}
            >
              {LIST_TITLE[list]} <strong>{count}</strong>
            </button>
          );
        })}
        <label className="map-search">
          <Search size={15} aria-hidden="true" />
          <input
            type="search"
            aria-label="테이블·컬럼 검색"
            placeholder="테이블·컬럼 찾기 (예: 국가, guid)"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
          {highlight && <small>{highlight.size}개</small>}
        </label>
        <span className="knowledge-version">
          지식 v{version.version} · {version.applied === 'automatic' ? '자동 반영' : '승인 반영'} ·{' '}
          {dateTime.format(new Date(version.created_at))}
        </span>
      </div>
      <div className="knowledge-body">
        <div className="knowledge-canvas">
          {drilled ? (
            <FocusMap
              key={drilled.id}
              table={drilled}
              tables={scope.tables}
              joins={scope.joins}
              focus={view.focus}
              words={words}
              onFocus={focusOn}
              onDrill={(id) => drillInto(id)}
              onOverview={() => go({ focus: view.focus, drill: null })}
              onBackground={clear}
            />
          ) : (
            <KnowledgeMap
              tables={scope.tables}
              joins={scope.joins}
              metrics={scope.metrics}
              terms={scope.snapshot.terms ?? []}
              focus={view.focus}
              highlight={highlight}
              onFocus={focusOn}
              onDrill={drillInto}
              onBackground={clear}
            />
          )}
        </div>
        <aside className="knowledge-inspector" aria-label="선택한 항목">
          <KnowledgeInspector
            scope={scope}
            focus={view.focus}
            drill={view.drill}
            back={history.length > 1 ? describe(history[history.length - 2], scope) : null}
            onBack={() => setHistory((steps) => steps.slice(0, -1))}
            onFocus={focusOn}
            onDrill={drillInto}
          />
        </aside>
      </div>
    </div>
  );
}
