import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, Sparkles } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  documentsApi,
  segmentPlace,
  type Box,
  type Evidence,
  type OutlineItem,
  type PageAnalysis,
  type Segment,
} from '../../lib/documents';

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

const place = (box: Box) => ({
  left: `${box.left * 100}%`,
  top: `${box.top * 100}%`,
  width: `${box.width * 100}%`,
  height: `${box.height * 100}%`,
});

/**
 * The page as an image, with what was read on it drawn in place: every mention as a
 * faint box, the chosen claim's words lit; optionally every line the reading found.
 */
function PageImage({
  projectId,
  documentId,
  segment,
  marks,
  lines,
  onPick,
}: {
  projectId: string;
  documentId: string;
  segment: Segment;
  marks: Mark[];
  lines: boolean;
  onPick: (id: string) => void;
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
  const boxed = marks.filter((m) => m.evidence.box);
  // The lit ones last, so they sit on top.
  const ordered = [...boxed.filter((m) => !m.active), ...boxed.filter((m) => m.active)];
  const firstLit = ordered.findIndex((m) => m.active);
  return (
    <div className="segment-image">
      <img
        src={page.data.url}
        alt={`${segmentPlace(segment)} 원본`}
        onError={() => setBroken(true)}
      />
      {lines &&
        segment.blocks
          .filter((b) => b.box)
          .map((b, i) => (
            <span key={`line-${i}`} className="segment-line" style={place(b.box!)} title={b.text} />
          ))}
      {ordered.map((m, i) => (
        <button
          key={i}
          type="button"
          className="segment-box"
          data-active={m.active}
          data-first={i === firstLit || undefined}
          style={place(m.evidence.box!)}
          aria-label={m.evidence.quote}
          title={m.evidence.quote}
          onClick={() => onPick(m.id)}
        />
      ))}
    </div>
  );
}

const FIGURE: Record<string, string> = {
  chart: '차트',
  table: '표',
  diagram: '도식',
  photo: '사진',
  screenshot: '화면',
  other: '그림',
};

/** What the model read on the page as a whole: a summary, and each figure with its facts. */
function PageReading({ analysis }: { analysis: PageAnalysis }) {
  if (analysis.kind === 'blank' || analysis.kind === 'decorative') {
    return (
      <p className="page-reading-empty">
        <Sparkles size={13} aria-hidden="true" />
        {analysis.kind === 'blank' ? '빈 쪽입니다' : '장식 쪽입니다'} · 읽을 내용이 없습니다
      </p>
    );
  }
  return (
    <aside className="page-reading" aria-label="AI 분석">
      <h4>
        <Sparkles size={13} aria-hidden="true" />
        AI 분석
        {analysis.document_type && <em>{analysis.document_type}</em>}
      </h4>
      {analysis.purpose && <p className="page-purpose">{analysis.purpose}</p>}
      <p>{analysis.summary}</p>
      {(analysis.key_information?.length ?? 0) > 0 && (
        <section className="page-figure">
          <h5>핵심 정보</h5>
          <ul>
            {analysis.key_information!.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      )}
      {analysis.figures.map((figure, i) => (
        <section key={i} className="page-figure">
          <h5>
            <em>{FIGURE[figure.kind] ?? '그림'}</em> {figure.title}
          </h5>
          <p>{figure.description}</p>
          {figure.facts.length > 0 && (
            <ul>
              {figure.facts.map((fact) => (
                <li key={fact}>{fact}</li>
              ))}
            </ul>
          )}
        </section>
      ))}
      {(analysis.uncertainties?.length ?? 0) > 0 && (
        <section className="page-figure page-uncertain">
          <h5>불확실한 점</h5>
          <ul>
            {analysis.uncertainties!.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      )}
    </aside>
  );
}

/**
 * The document one page at a time: a strip showing where the evidence is, the page
 * with its image and what the model read on it, and its text with every mention marked.
 * Only the page shown and its neighbours are fetched.
 */
export function DocumentViewer({
  projectId,
  documentId,
  outline,
  at,
  segment,
  marks,
  onGo,
  onPick,
}: {
  projectId: string;
  documentId: string;
  outline: OutlineItem[];
  /** The index of the segment shown. */
  at: number;
  segment: Segment | undefined;
  marks: Mark[];
  onGo: (index: number) => void;
  onPick: (id: string) => void;
}) {
  const root = useRef<HTMLDivElement>(null);
  const [lines, setLines] = useState(false);
  const position = outline.findIndex((item) => item.index === at);
  const go = (step: number) => {
    const next = outline[position + step];
    if (next) onGo(next.index);
  };
  const own = marks.filter((m) => m.evidence.segment === at);
  const active = own.find((m) => m.active);
  const target = active ? `${active.evidence.segment}:${active.evidence.start}` : '';
  useEffect(() => {
    if (!target || !segment) return;
    // On a page image the lit box shows where it is; in text, the lit words.
    const found =
      root.current?.querySelector('.segment-box[data-first="true"]') ??
      root.current?.querySelector('mark[data-first="true"]');
    found?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }, [target, segment]);
  const litWithoutBox = own.some((m) => m.active && !m.evidence.box);

  return (
    <div
      ref={root}
      className="document-viewer"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === 'ArrowRight') go(1);
        if (event.key === 'ArrowLeft') go(-1);
      }}
    >
      <div className="viewer-bar">
        <button type="button" aria-label="이전 쪽" disabled={position <= 0} onClick={() => go(-1)}>
          <ChevronLeft size={16} aria-hidden="true" />
        </button>
        <select
          aria-label="쪽 고르기"
          value={at}
          onChange={(event) => onGo(Number(event.target.value))}
        >
          {outline.map((item) => (
            <option key={item.index} value={item.index}>
              {segmentPlace(item)}
              {item.title ? ` · ${item.title}` : ''}
              {item.evidence ? ` · 근거 ${item.evidence}` : ''}
            </option>
          ))}
        </select>
        <span className="viewer-count">
          {position + 1} / {outline.length}
        </span>
        <button
          type="button"
          aria-label="다음 쪽"
          disabled={position >= outline.length - 1}
          onClick={() => go(1)}
        >
          <ChevronRight size={16} aria-hidden="true" />
        </button>
        {segment?.blocks.some((b) => b.box) && (
          <label className="segment-lines-toggle">
            <input type="checkbox" checked={lines} onChange={(e) => setLines(e.target.checked)} />
            판독한 줄 보기
          </label>
        )}
      </div>
      {outline.length > 1 && (
        <div className="viewer-strip" role="group" aria-label="쪽별 근거">
          {outline.map((item) => (
            <button
              key={item.index}
              type="button"
              aria-label={`${segmentPlace(item)}${item.evidence ? `, 근거 ${item.evidence}` : ''}`}
              aria-current={item.index === at || undefined}
              data-evidence={item.evidence > 0}
              data-lit={
                marks.some((m) => m.active && m.evidence.segment === item.index) || undefined
              }
              title={item.summary || segmentPlace(item)}
              onClick={() => onGo(item.index)}
            />
          ))}
        </div>
      )}
      {!segment ? (
        <div className="segment loading" aria-hidden="true" />
      ) : (
        <section className="segment" aria-label={segmentPlace(segment)}>
          <header>
            <span>{segmentPlace(segment)}</span>
            {segment.title && <strong>{segment.title}</strong>}
          </header>
          {segment.image_key ? (
            <div className={`segment-page${segment.analysis ? ' with-reading' : ''}`}>
              <PageImage
                projectId={projectId}
                documentId={documentId}
                segment={segment}
                marks={own}
                lines={lines}
                onPick={onPick}
              />
              {segment.analysis && <PageReading analysis={segment.analysis} />}
            </div>
          ) : (
            segment.analysis && <PageReading analysis={segment.analysis} />
          )}
          {segment.image_key ? (
            // The page is the source; the words read from it are there to check. A claim
            // read from a figure has no box: its words are in the text, so the text opens.
            <details key={`${at}:${litWithoutBox}`} className="segment-read" open={litWithoutBox}>
              <summary>판독한 글자</summary>
              <p className="segment-text">{marked(segment.text, own, onPick)}</p>
            </details>
          ) : (
            <p className="segment-text">{marked(segment.text, own, onPick)}</p>
          )}
        </section>
      )}
    </div>
  );
}
