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
import { conceptGraph } from '../../lib/concept-graph';
import { MiniGraph } from './MiniGraph';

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
  concepts: number | null | undefined,
  documents: number | undefined,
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
      caption: '업무 개념과 그 관계, 지표와 배운 용어',
      value: concepts,
    },
    {
      kind: 'documents',
      icon: FileText,
      title: '문서',
      caption: '원문과 분석 결과',
      value: documents,
    },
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
  /** The active knowledge, drawn in miniature; opens the knowledge graph. */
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
          aria-label="지식 그래프 보기"
          onClick={open('knowledge')}
        >
          <MiniGraph snapshot={snapshot} />
          <span>
            개념 {conceptGraph(snapshot, snapshot.tables).concepts.length} · 지표{' '}
            {snapshot.metrics.filter((m) => m.status === 'valid').length} · 배운 용어{' '}
            {snapshot.terms?.length ?? 0}
          </span>
        </button>
      ) : (
        <div className="sources-panel-preview" aria-hidden="true">
          <GitBranch size={24} />
          <span>분석이 끝나면 지식 그래프가 여기에 나타납니다.</span>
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
