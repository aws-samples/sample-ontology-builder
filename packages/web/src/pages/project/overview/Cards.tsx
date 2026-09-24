import { Braces, Database, FileSpreadsheet, FileText, Hexagon, Sparkles } from 'lucide-react';
import { forwardRef, type ReactNode } from 'react';
import {
  share,
  type ConceptRow,
  type DocumentsCard as DocumentsSummary,
  type Share,
  type SourceCard as SourceSummary,
} from '../../../lib/overview';

/** A count drawn as short strokes, lit to its share. */
export function Ticks({
  value,
  of = 1,
  count = 8,
  warm = false,
}: {
  value: number;
  of?: number;
  count?: number;
  warm?: boolean;
}) {
  const lit = of ? Math.round((value / of) * count) : 0;
  return (
    <span className={`ticks${warm ? ' warm' : ''}`} aria-hidden="true">
      {Array.from({ length: count }, (_, i) => (
        <i key={i} className={i < lit ? 'on' : undefined} />
      ))}
    </span>
  );
}

function ShareRow({ label, value }: { label: string; value: Share }) {
  const pct = Math.round(share(value) * 100);
  return (
    <div className="card-row">
      <span className="card-row-pct figure">{value.whole ? `${pct}%` : '—'}</span>
      <span className="card-row-label">{label}</span>
      <span className="meter" aria-hidden="true">
        <span style={{ width: `${pct}%` }} />
      </span>
    </div>
  );
}

type Press = { onPress: (element: HTMLElement) => void; expanded: boolean };

const CardButton = forwardRef<
  HTMLButtonElement,
  Press & { label: string; className?: string; children: ReactNode }
>(function CardButton({ onPress, expanded, label, className, children }, ref) {
  return (
    <button
      ref={ref}
      type="button"
      className={`glass-card ${className ?? ''}`}
      aria-label={label}
      aria-expanded={expanded}
      onClick={(event) => onPress(event.currentTarget)}
    >
      {children}
    </button>
  );
});

export const SourceCardView = forwardRef<
  HTMLButtonElement,
  Press & { source: SourceSummary; progress?: string }
>(function SourceCardView({ source, progress, ...press }, ref) {
  const Icon = source.kind === 'csv_upload' ? FileSpreadsheet : Database;
  return (
    <CardButton
      ref={ref}
      {...press}
      label={`데이터베이스 ${source.name}${progress ? ` · 분석 중 · ${progress}` : ''}`}
      className="source-card"
    >
      <div className="card-head">
        <span className="card-icon">
          <Icon size={15} aria-hidden="true" />
        </span>
        <span className="card-title">
          <strong>{source.name}</strong>
          <small>
            테이블 {source.tables} · 조인 {source.joins}
          </small>
        </span>
        <span className={`status-dot${progress ? ' running' : ''}`} aria-hidden="true" />
      </div>
      <div className="card-sub">
        <span>
          지표 <b className="figure">{source.metrics.part}</b>
        </span>
        <Ticks value={source.metrics.part} of={Math.max(source.metrics.whole, 1)} count={14} />
      </div>
      <div className="card-rows">
        <ShareRow label="지표 검증" value={source.metrics} />
        <ShareRow label="행 키 확인" value={source.keys} />
        <ShareRow label="개념 연결" value={source.concepts} />
      </div>
      {progress && <p className="card-live">분석 중 · {progress}</p>}
    </CardButton>
  );
});

export const DocumentsCardView = forwardRef<
  HTMLButtonElement,
  Press & { documents: DocumentsSummary }
>(function DocumentsCardView({ documents, ...press }, ref) {
  return (
    <CardButton ref={ref} {...press} label="문서" className="source-card">
      <div className="card-head">
        <span className="card-icon">
          <FileText size={15} aria-hidden="true" />
        </span>
        <span className="card-title">
          <strong>문서</strong>
          <small>
            {documents.total}개 · {documents.pages}쪽
          </small>
        </span>
        <span
          className={`status-dot${documents.processing ? ' running' : ''}`}
          aria-hidden="true"
        />
      </div>
      <div className="card-sub">
        <span>
          개체 <b className="figure">{documents.instances}</b>
        </span>
        <Ticks value={documents.analyzed} of={Math.max(documents.total, 1)} count={14} />
      </div>
      <div className="card-rows">
        <ShareRow label="분석 완료" value={{ part: documents.analyzed, whole: documents.total }} />
        {documents.processing > 0 && (
          <ShareRow
            label="분석 중"
            value={{ part: documents.processing, whole: documents.total }}
          />
        )}
      </div>
    </CardButton>
  );
});

export const ApiCardView = forwardRef<HTMLButtonElement, Press>(function ApiCardView(press, ref) {
  return (
    <CardButton ref={ref} {...press} label="API" className="source-card quiet">
      <div className="card-head">
        <span className="card-icon">
          <Braces size={15} aria-hidden="true" />
        </span>
        <span className="card-title">
          <strong>API</strong>
          <small>연결한 API 없음</small>
        </span>
      </div>
    </CardButton>
  );
});

export const ConceptRowView = forwardRef<
  HTMLButtonElement,
  Press & { concept: ConceptRow; most: number }
>(function ConceptRowView({ concept, most, ...press }, ref) {
  const Icon = concept.fromDocument ? Sparkles : Hexagon;
  return (
    <CardButton ref={ref} {...press} label={`개념 ${concept.label}`} className="concept-card">
      <span className="card-icon">
        <Icon size={15} aria-hidden="true" />
      </span>
      <span className="card-title">
        <strong>{concept.label}</strong>
        <small>
          <Ticks value={concept.tables + concept.documents.length} of={most} count={6} />
          <span>
            테이블 {concept.tables}
            {concept.documents.length > 0 && ` · 문서 ${concept.documents.length}`}
          </span>
        </small>
      </span>
      <span
        className={`pill-count${concept.problems ? ' warm' : concept.relations ? '' : ' quiet'}`}
        title={`관계 ${concept.relations}`}
      >
        {concept.relations}
      </span>
    </CardButton>
  );
});
