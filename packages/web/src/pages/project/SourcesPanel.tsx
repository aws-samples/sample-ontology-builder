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

export type SourceKind = 'databases' | 'knowledge' | 'documents' | 'apis';

export type SourceSummary = {
  kind: SourceKind;
  icon: LucideIcon;
  title: string;
  caption: string;
  /** Undefined while loading; null when the feature is not available yet. */
  value: number | null | undefined;
};

export function summaries(databaseCount: number | undefined): SourceSummary[] {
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
      caption: '승인된 정의와 관계',
      value: null,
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
  onOpen,
}: {
  items: SourceSummary[];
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
      <div className="sources-panel-preview" aria-hidden="true">
        <GitBranch size={24} />
        <span>표시할 지식 관계가 없습니다.</span>
      </div>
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
