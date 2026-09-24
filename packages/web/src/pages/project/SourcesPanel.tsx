import {
  ArrowRight,
  ArrowUpRight,
  Braces,
  Database,
  FileText,
  GitBranch,
  Layers3,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { runProgress, type AnalysisRun } from '../../lib/analyses';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { MiniMap } from './MiniMap';

export type SourceKind = 'databases' | 'knowledge' | 'documents' | 'apis';

export type SourceSummary = {
  kind: SourceKind;
  icon: LucideIcon;
  title: string;
  caption: string;
  /** Undefined while loading; null when the feature is not available yet. */
  value: number | null | undefined;
};

export function summaries(
  databaseCount: number | undefined,
  knownTables: number | null | undefined,
): SourceSummary[] {
  return [
    {
      kind: 'databases',
      icon: Database,
      title: '데이터베이스',
      caption: '연결된 데이터',
      value: databaseCount,
    },
    {
      kind: 'knowledge',
      icon: GitBranch,
      title: '지식 그래프',
      caption: '분석으로 확인한 관계와 지표',
      value: knownTables,
    },
    { kind: 'documents', icon: FileText, title: '문서', caption: '원문과 분석 결과', value: null },
    { kind: 'apis', icon: Braces, title: 'API', caption: '등록된 호출 계약', value: null },
  ];
}

export function displayValue(value: SourceSummary['value']) {
  return value === undefined ? '···' : value === null ? '—' : value.toLocaleString('ko');
}

/**
 * The project's sources at a glance. Each row opens its own view; the heading and
 * footer open the directory of all sources.
 */
export function SourcesPanel({
  items,
  snapshot,
  running = [],
  onOpen,
}: {
  items: SourceSummary[];
  /** Analyses in progress, shown under the map. */
  running?: AnalysisRun[];
  /** The active knowledge, drawn in miniature; opens the knowledge map. */
  snapshot: KnowledgeSnapshot | undefined;
  onOpen: (kind: SourceKind | undefined, origin: DOMRect) => void;
}) {
  const open = (kind?: SourceKind) => (event: React.MouseEvent<HTMLButtonElement>) =>
    onOpen(kind, event.currentTarget.getBoundingClientRect());

  return (
    <aside className="sources-panel" aria-label="소스">
      <button type="button" className="sources-panel-heading" onClick={open()}>
        <span className="sources-symbol" aria-hidden="true">
          <Layers3 size={22} />
        </span>
        <span>
          <strong>소스</strong>
          <small>대화에 연결된 자료와 지식</small>
        </span>
        <ArrowUpRight size={17} aria-hidden="true" />
      </button>
      {snapshot?.tables.length ? (
        <button
          type="button"
          className="sources-panel-preview"
          aria-label="지식 지도 보기"
          onClick={open('knowledge')}
        >
          <MiniMap snapshot={snapshot} />
          <span>
            테이블 {snapshot.tables.length} · 조인 {snapshot.joins.length} · 지표{' '}
            {snapshot.metrics.filter((m) => m.status === 'valid').length}
          </span>
        </button>
      ) : (
        <div className="sources-panel-preview" aria-hidden="true">
          <GitBranch size={24} />
          <span>분석이 끝나면 지식 지도가 여기에 나타납니다.</span>
        </div>
      )}
      {running.length > 0 && (
        <button type="button" className="sources-panel-activity" onClick={open('databases')}>
          <span className="activity-dot" aria-hidden="true" />
          분석 중 · {runProgress(running[0])}
          {running.length > 1 && ` 외 ${running.length - 1}개`}
        </button>
      )}
      <ul className="sources-panel-stats">
        {items.map((item) => (
          <li key={item.kind}>
            <button
              type="button"
              className={`sources-stat sources-stat-${item.kind}`}
              aria-label={`${item.title} 보기`}
              onClick={open(item.kind)}
            >
              <span>
                <item.icon size={14} aria-hidden="true" />
                {item.title}
              </span>
              <strong>{displayValue(item.value)}</strong>
            </button>
          </li>
        ))}
      </ul>
      <button type="button" className="sources-panel-footer" onClick={open()}>
        소스 살펴보기
        <ArrowRight size={16} aria-hidden="true" />
      </button>
    </aside>
  );
}
