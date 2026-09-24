import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { documentsApi, type Evidence, type Segment } from '../../lib/documents';

/** A span of a segment's text to mark, and what picking it opens. */
export type Mark = { evidence: Evidence; id: string; active: boolean };

/**
 * The segment's text with its marks. Marks may overlap: the text is cut at every
 * boundary, and each piece takes the marks that cover it (the active one wins).
 */
function marked(text: string, marks: Mark[], onPick: (id: string) => void): ReactNode[] {
  const cuts = new Set([0, text.length]);
  for (const m of marks) {
    cuts.add(Math.max(0, Math.min(text.length, m.evidence.start)));
    cuts.add(Math.max(0, Math.min(text.length, m.evidence.end)));
  }
  const points = [...cuts].sort((a, b) => a - b);
  const pieces: ReactNode[] = [];
  for (let i = 0; i < points.length - 1; i++) {
    const [from, to] = [points[i], points[i + 1]];
    const covering = marks.filter((m) => m.evidence.start <= from && m.evidence.end >= to);
    const piece = text.slice(from, to);
    if (!covering.length) {
      pieces.push(piece);
      continue;
    }
    const lead = covering.find((m) => m.active) ?? covering[0];
    pieces.push(
      <mark
        key={from}
        data-active={lead.active}
        data-first={lead.active && from === lead.evidence.start ? true : undefined}
        onClick={() => onPick(lead.id)}
      >
        {piece}
      </mark>,
    );
  }
  return pieces;
}

function where(segment: Segment): string {
  if (segment.kind === 'page') return `${segment.page ?? segment.index + 1}쪽`;
  if (segment.kind === 'slide') return `슬라이드 ${segment.page ?? segment.index + 1}`;
  if (segment.kind === 'sheet') return `시트 ${segment.index + 1}`;
  if (segment.start_s !== null) {
    const time = (s: number) =>
      `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
    return `${time(segment.start_s)}–${time(segment.end_s ?? segment.start_s)}`;
  }
  return `조각 ${segment.index + 1}`;
}

function PageImage({
  projectId,
  documentId,
  segment,
  marks,
}: {
  projectId: string;
  documentId: string;
  segment: Segment;
  marks: Mark[];
}) {
  const [broken, setBroken] = useState(false);
  const page = useQuery({
    queryKey: ['document-page', projectId, documentId, segment.index],
    queryFn: () => documentsApi.page(projectId, documentId, segment.index),
    staleTime: 50 * 60 * 1000, // the URL is signed for an hour
  });
  if (page.isError || broken) {
    return <p className="segment-image-missing">이 쪽의 원본 이미지를 불러오지 못했습니다.</p>;
  }
  if (!page.data) return <div className="segment-image loading" aria-hidden="true" />;
  return (
    <div className="segment-image">
      <img src={page.data.url} alt={`${where(segment)} 원본`} onError={() => setBroken(true)} />
      {marks
        .filter((m) => m.evidence.box && m.active)
        .map((m, i) => (
          <span
            key={i}
            className="segment-box"
            style={{
              left: `${m.evidence.box!.left * 100}%`,
              top: `${m.evidence.box!.top * 100}%`,
              width: `${m.evidence.box!.width * 100}%`,
              height: `${m.evidence.box!.height * 100}%`,
            }}
          />
        ))}
    </div>
  );
}

/**
 * The document as it was read, segment by segment: page images where there are any,
 * and the text with every mention marked. The chosen claim's words are lit and
 * scrolled into view.
 */
export function DocumentViewer({
  projectId,
  documentId,
  segments,
  marks,
  onPick,
}: {
  projectId: string;
  documentId: string;
  segments: Segment[];
  marks: Mark[];
  onPick: (id: string) => void;
}) {
  const root = useRef<HTMLDivElement>(null);
  const active = marks.find((m) => m.active);
  const target = active ? `${active.evidence.segment}:${active.evidence.start}` : '';
  useEffect(() => {
    if (!target) return;
    const found = root.current?.querySelector('mark[data-first="true"]');
    found?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }, [target]);
  return (
    <div ref={root} className="document-viewer">
      {segments.map((segment) => {
        const own = marks.filter((m) => m.evidence.segment === segment.index);
        return (
          <section key={segment.index} className="segment" aria-label={where(segment)}>
            <header>
              <span>{where(segment)}</span>
              {segment.title && <strong>{segment.title}</strong>}
            </header>
            {segment.image_key && (
              <PageImage
                projectId={projectId}
                documentId={documentId}
                segment={segment}
                marks={own}
              />
            )}
            <p className="segment-text">{marked(segment.text, own, onPick)}</p>
          </section>
        );
      })}
    </div>
  );
}
