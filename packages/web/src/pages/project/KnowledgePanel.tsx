import { ArrowRight, ArrowUpRight, Braces, Database, FileText, GitBranch } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { runProgress, type AnalysisRun } from '../../lib/analyses';
import { conceptGraph } from '../../lib/concept-graph';
import type { ChangeSet, KnowledgeSnapshot, KnowledgeVersion } from '../../lib/knowledge';
import type { View } from '../source/knowledge-focus';
import { MiniGraph } from './MiniGraph';

/** The kinds of source: where the knowledge comes from. */
export type SourceKind = 'databases' | 'documents' | 'apis';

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

const TOP_CONCEPTS = 5;

/** Checked metrics per version, as a small line. */
function Growth({ versions }: { versions: KnowledgeVersion[] }) {
  const points = [...versions].sort((a, b) => a.version - b.version);
  if (points.length < 2) return null;
  const values = points.map((v) => v.valid_metrics);
  const max = Math.max(...values, 1);
  const min = Math.min(...values);
  const width = 200;
  const height = 34;
  const x = (i: number) => (i / (points.length - 1)) * width;
  const y = (v: number) => height - 3 - ((v - min) / Math.max(max - min, 1)) * (height - 6);
  const line = values.map((v, i) => `${i ? 'L' : 'M'} ${x(i).toFixed(1)} ${y(v).toFixed(1)}`);
  const last = points[points.length - 1];
  return (
    <div className="knowledge-growth">
      <div className="knowledge-section-title">
        <span>지식의 흐름</span>
        <small>
          v{last.version} · 검증된 지표 {last.valid_metrics}
        </small>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true">
        <path d={`${line.join(' ')} L ${width} ${height} L 0 ${height} Z`} className="area" />
        <path d={line.join(' ')} className="line" />
      </svg>
    </div>
  );
}

/**
 * What the project knows, at a glance: the knowledge graph in miniature, what waits
 * for a person, the main concepts, how it grew; and, below, where it comes from (the
 * sources, opened as their own list).
 */
export function KnowledgePanel({
  snapshot,
  changes,
  versions,
  sources,
  running = [],
  onOpenKnowledge,
  onOpenSources,
}: {
  snapshot: KnowledgeSnapshot | undefined;
  changes: ChangeSet[];
  versions: KnowledgeVersion[];
  sources: SourceSummary[];
  /** Analyses in progress. */
  running?: AnalysisRun[];
  /** Opens the knowledge graph, on a concept or a list when given. */
  onOpenKnowledge: (initial?: View) => void;
  /** Opens the sources, on one kind when given. */
  onOpenSources: (kind: SourceKind | undefined, origin: DOMRect) => void;
}) {
  const graph = snapshot ? conceptGraph(snapshot, snapshot.tables) : undefined;
  const pending = changes.filter((c) => c.status === 'pending').length;
  const proposals = snapshot?.metrics.filter((m) => m.proposed).length ?? 0;
  const doubted = snapshot?.concepts?.filter((c) => c.problems?.length).length ?? 0;
  const review = [
    { label: '검토 대기 변경', count: pending, list: 'proposals' as const },
    { label: '재분석이 바꾼 지표', count: proposals, list: 'proposals' as const },
    { label: '확인 필요한 개념', count: doubted, list: 'reviews' as const },
  ].filter((r) => r.count > 0);
  const concepts = [...(graph?.concepts ?? [])]
    .sort((a, b) => b.tables.length - a.tables.length)
    .slice(0, TOP_CONCEPTS);
  const most = Math.max(1, ...concepts.map((c) => c.tables.length));
  const relations = (name: string) =>
    graph?.links.filter((l) => l.from === name || l.to === name).length ?? 0;

  return (
    <aside className="sources-panel knowledge-panel" aria-label="지식">
      <button type="button" className="sources-panel-heading" onClick={() => onOpenKnowledge()}>
        <span className="sources-symbol" aria-hidden="true">
          <GitBranch size={21} />
        </span>
        <span>
          <strong>지식</strong>
          <small>이 프로젝트가 알게 된 것</small>
        </span>
        <ArrowUpRight size={17} aria-hidden="true" />
      </button>

      {snapshot?.tables.length ? (
        <button
          type="button"
          className="sources-panel-preview"
          aria-label="지식 그래프 보기"
          onClick={() => onOpenKnowledge()}
        >
          <MiniGraph snapshot={snapshot} />
          <span>
            개념 {graph?.concepts.length ?? 0} · 지표{' '}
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
        <button
          type="button"
          className="sources-panel-activity"
          onClick={(event) =>
            onOpenSources('databases', event.currentTarget.getBoundingClientRect())
          }
        >
          <span className="activity-dot" aria-hidden="true" />
          분석 중 · {runProgress(running[0])}
          {running.length > 1 && ` 외 ${running.length - 1}개`}
        </button>
      )}

      {review.length > 0 && (
        <section className="knowledge-review" aria-label="확인할 것">
          <div className="knowledge-section-title">
            <span>확인할 것</span>
          </div>
          {review.map((r) => (
            <button
              key={r.label}
              type="button"
              className="knowledge-review-row"
              onClick={() =>
                onOpenKnowledge({ focus: { kind: 'list', list: r.list }, drill: null })
              }
            >
              <span>{r.label}</span>
              <strong>{r.count}</strong>
            </button>
          ))}
        </section>
      )}

      {concepts.length > 0 && (
        <section className="knowledge-concepts" aria-label="주요 개념">
          <div className="knowledge-section-title">
            <span>주요 개념</span>
            <small>관계</small>
          </div>
          <ul>
            {concepts.map((c) => (
              <li key={c.concept.name}>
                <button
                  type="button"
                  aria-label={`개념 ${c.concept.label}`}
                  onClick={() =>
                    onOpenKnowledge({ focus: { kind: 'concept', id: c.concept.name }, drill: null })
                  }
                >
                  <span className="knowledge-concept-name">{c.concept.label}</span>
                  <span className="knowledge-concept-bar" aria-hidden="true">
                    <span style={{ width: `${(c.tables.length / most) * 100}%` }} />
                  </span>
                  <strong>{relations(c.concept.name)}</strong>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <Growth versions={versions} />

      <button
        type="button"
        className="knowledge-sources"
        aria-label="소스 보기"
        onClick={(event) => onOpenSources(undefined, event.currentTarget.getBoundingClientRect())}
      >
        <span className="knowledge-sources-title">
          소스
          <ArrowRight size={15} aria-hidden="true" />
        </span>
        <span className="knowledge-sources-counts">
          {sources.map((s) => (
            <span key={s.kind}>
              <s.icon size={13} aria-hidden="true" />
              {s.title} <strong>{displayValue(s.value)}</strong>
            </span>
          ))}
        </span>
      </button>
    </aside>
  );
}
