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

const RECENT = 3;

type Change = { version: number; at: string; what: string; detail: string };

/** What each recent version changed, and what made it (an analysis, an edit, a word). */
export function recentChanges(versions: KnowledgeVersion[], changes: ChangeSet[]): Change[] {
  const ordered = [...versions].sort((a, b) => a.version - b.version);
  const byVersion = new Map(
    changes.filter((c) => c.applied_version !== null).map((c) => [c.applied_version, c]),
  );
  return ordered
    .map((v, i) => {
      const before = ordered[i - 1];
      const delta = (label: string, now: number, then?: number) => {
        const d = then === undefined ? 0 : now - then;
        return d ? `${label} ${d > 0 ? '+' : ''}${d}` : '';
      };
      const counts = [
        delta('지표', v.valid_metrics, before?.valid_metrics),
        delta('조인', v.joins, before?.joins),
        delta('테이블', v.tables, before?.tables),
      ].filter(Boolean);
      if (v.origin.startsWith('analysis')) {
        return {
          version: v.version,
          at: v.created_at,
          what: before ? '재분석' : '첫 분석',
          detail: before
            ? counts.join(' · ') || '바뀐 수치 없음'
            : `지표 ${v.valid_metrics} · 조인 ${v.joins} · 테이블 ${v.tables}`,
        };
      }
      if (v.origin.startsWith('conversation')) {
        return { version: v.version, at: v.created_at, what: '대화', detail: '용어를 배움' };
      }
      const change = byVersion.get(v.version);
      return {
        version: v.version,
        at: v.created_at,
        what: '편집',
        detail: change?.title || counts.join(' · ') || '지식 편집 반영',
      };
    })
    .reverse()
    .slice(0, RECENT);
}

function RecentChanges({
  versions,
  changes,
}: {
  versions: KnowledgeVersion[];
  changes: ChangeSet[];
}) {
  const recent = recentChanges(versions, changes);
  if (!recent.length) return null;
  return (
    <section className="knowledge-recent" aria-label="최근 변화">
      <div className="knowledge-section-title">
        <span>최근 변화</span>
      </div>
      <ol>
        {recent.map((c) => (
          <li key={c.version}>
            <span className="knowledge-recent-version">v{c.version}</span>
            <span className="knowledge-recent-body">
              <strong>{c.what}</strong>
              <small>{c.detail}</small>
            </span>
            <time dateTime={c.at}>
              {new Date(c.at).toLocaleString('ko', {
                month: 'numeric',
                day: 'numeric',
                hour: 'numeric',
                minute: '2-digit',
              })}
            </time>
          </li>
        ))}
      </ol>
    </section>
  );
}

/**
 * What the project knows, at a glance: the knowledge graph in miniature, where it
 * comes from (the sources, opened as their own list), what waits for a person, and what
 * changed lately.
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

      <RecentChanges versions={versions} changes={changes} />
    </aside>
  );
}
