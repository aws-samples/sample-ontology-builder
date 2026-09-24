import { useQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';
import { useMemo, useState } from 'react';
import { knowledgeApi } from '../../lib/knowledge';
import { KnowledgeInspector } from './KnowledgeInspector';
import { KnowledgeMap, type Selection } from './KnowledgeMap';

const dateTime = new Intl.DateTimeFormat('ko', { dateStyle: 'medium', timeStyle: 'short' });

export function useKnowledge(projectId: string) {
  return useQuery({
    queryKey: ['knowledge', projectId],
    queryFn: () => knowledgeApi.active(projectId),
    retry: false,
  });
}

/** What the analysis learned, as a map and in words: one source, or the whole project. */
export function KnowledgeView({ projectId, sourceId }: { projectId: string; sourceId?: string }) {
  const knowledge = useKnowledge(projectId);
  const [selection, setSelection] = useState<Selection>(null);
  const [search, setSearch] = useState('');
  const view = useMemo(() => {
    const snapshot = knowledge.data?.snapshot;
    if (!snapshot) return null;
    const tables = snapshot.tables.filter((t) => !sourceId || t.source_id === sourceId);
    const ids = new Set(tables.map((t) => t.id));
    const joins = snapshot.joins.filter((j) => ids.has(j.child_table) && ids.has(j.parent_table));
    const metrics = snapshot.metrics.filter((m) => ids.has(m.table));
    return { snapshot, tables, joins, metrics };
  }, [knowledge.data, sourceId]);

  if (knowledge.isPending) return <p className="page-status">지식을 불러오는 중</p>;
  if (knowledge.isError || !view) {
    return (
      <p className="sources-empty-copy">분석이 끝나 지식이 반영되면 여기에 지도가 나타납니다.</p>
    );
  }
  if (!view.tables.length) {
    return (
      <p className="sources-empty-copy">이 소스의 테이블은 아직 지식에 반영되지 않았습니다.</p>
    );
  }
  const words = search.trim().toLocaleLowerCase('ko');
  const highlight = words
    ? new Set(
        view.tables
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
  const valid = view.metrics.filter((m) => m.status === 'valid').length;
  const proposals = view.metrics.filter((m) => m.proposed).length;
  return (
    <div className="knowledge-view">
      <div className="knowledge-summary">
        <span>
          테이블 <strong>{view.tables.length}</strong>
        </span>
        <span>
          확인된 조인 <strong>{view.joins.length}</strong>
        </span>
        <span>
          지표 <strong>{valid}</strong>
        </span>
        <span>
          코드 목록 <strong>{view.snapshot.code_domains.length}</strong>
        </span>
        <span className={(view.snapshot.terms?.length ?? 0) > 0 ? 'summary-learned' : undefined}>
          배운 용어 <strong>{view.snapshot.terms?.length ?? 0}</strong>
        </span>
        {proposals > 0 && (
          <span className="summary-attention">
            검토할 변경 제안 <strong>{proposals}</strong>
          </span>
        )}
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
          <KnowledgeMap
            tables={view.tables}
            joins={view.joins}
            metrics={view.metrics}
            terms={view.snapshot.terms ?? []}
            selection={selection}
            highlight={highlight}
            onSelect={setSelection}
          />
        </div>
        <aside className="knowledge-inspector" aria-label="선택한 항목">
          <KnowledgeInspector
            snapshot={view.snapshot}
            selection={selection}
            onSelect={setSelection}
          />
        </aside>
      </div>
    </div>
  );
}
