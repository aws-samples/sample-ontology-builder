import { useQuery } from '@tanstack/react-query';
import {
  ChevronLeft,
  ChevronRight,
  Maximize2,
  Minimize2,
  Minus,
  Plus,
  Sparkles,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  documentsApi,
  segmentPlace,
  type Box,
  type Evidence,
  type OutlineItem,
  type PageAnalysis,
  type Segment,
} from '../../lib/documents';
import { marked, SourceText } from './SourceText';
import { keys } from '../../lib/query-keys';
import { scrollMotion } from '../../components/motion';

/** A span of a segment's text to mark, and what picking it opens. */
export type Mark = { evidence: Evidence; id: string; active: boolean };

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
  version,
}: {
  projectId: string;
  documentId: string;
  segment: Segment;
  marks: Mark[];
  lines: boolean;
  onPick: (id: string) => void;
  version?: number;
}) {
  const { t } = useTranslation('documents');
  const [broken, setBroken] = useState(false);
  const page = useQuery({
    queryKey: [
      ...keys.documentPart(projectId, documentId, 'page', segment.index),
      version ?? 'legacy',
    ],
    queryFn: () => documentsApi.page(projectId, documentId, segment.index, version),
    staleTime: 50 * 60 * 1000, // the URL is signed for an hour
  });
  if (page.isError || broken) {
    return <p className="segment-image-missing">{t('viewer.imageMissing')}</p>;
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
        alt={t('viewer.imageAlt', { place: segmentPlace(segment) })}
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

const FIGURES = ['chart', 'table', 'diagram', 'photo', 'screenshot', 'other'] as const;
type Figure = (typeof FIGURES)[number];
const figureKind = (kind: string): Figure =>
  (FIGURES as readonly string[]).includes(kind) ? (kind as Figure) : 'other';

/** What the model read on the page as a whole: a summary, and each figure with its facts. */
export function PageReading({ analysis }: { analysis: PageAnalysis }) {
  const { t } = useTranslation('documents');
  if (analysis.kind === 'blank' || analysis.kind === 'decorative') {
    return (
      <p className="page-reading-empty">
        <Sparkles size={13} aria-hidden="true" />
        {analysis.kind === 'blank' ? t('reading.blank') : t('reading.decorative')}
      </p>
    );
  }
  return (
    <aside className="page-reading" aria-label={t('reading.title')}>
      <h4>
        <Sparkles size={13} aria-hidden="true" />
        {t('reading.title')}
        {analysis.document_type && <em>{analysis.document_type}</em>}
      </h4>
      {analysis.purpose && <p className="page-purpose">{analysis.purpose}</p>}
      <p>{analysis.summary}</p>
      {!!analysis.checks?.length && (
        <details className="page-figure">
          <summary>{t('reading.checks', { count: analysis.checks.length })}</summary>
          {analysis.checks.map((check, index) => (
            <section key={index}>
              <strong>{check.question}</strong>
              <p>{check.answer}</p>
              {check.status !== 'read' && <small>{t('reading.checkIncomplete')}</small>}
            </section>
          ))}
        </details>
      )}
      {!!analysis.transcriptions?.length && (
        <section className="page-figure">
          <h5>{t('reading.transcriptions')}</h5>
          {analysis.transcriptions.map((reading, index) => (
            <blockquote key={index}>{reading.text}</blockquote>
          ))}
        </section>
      )}
      {(analysis.key_information?.length ?? 0) > 0 && (
        <section className="page-figure">
          <h5>{t('reading.keyInformation')}</h5>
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
            <em>{t(`figure.${figureKind(figure.kind)}`)}</em> {figure.title}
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
          <h5>{t('reading.uncertainties')}</h5>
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
 * with its original image or text and every mention marked.
 * Only the page shown and its neighbours are fetched.
 */
export function DocumentViewer({
  projectId,
  documentId,
  outline,
  at,
  segment,
  mediaType,
  marks,
  onGo,
  onPick,
  sourceFocused = false,
  onFocusSource,
  version,
}: {
  projectId: string;
  documentId: string;
  outline: OutlineItem[];
  /** The index of the segment shown. */
  at: number;
  segment: Segment | undefined;
  /** The document's file type: plain text is shown as it is, the rest as markdown. */
  mediaType: string;
  marks: Mark[];
  onGo: (index: number) => void;
  onPick: (id: string) => void;
  sourceFocused?: boolean;
  onFocusSource?: () => void;
  version?: number;
}) {
  const { t } = useTranslation('documents');
  const root = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const [lines, setLines] = useState(false);
  const [zoom, setZoom] = useState(100);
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
    found?.scrollIntoView({ block: 'center', behavior: scrollMotion() });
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
        <button
          type="button"
          aria-label={t('viewer.previous')}
          disabled={position <= 0}
          onClick={() => go(-1)}
        >
          <ChevronLeft size={16} aria-hidden="true" />
        </button>
        <select
          aria-label={t('viewer.choosePage')}
          value={at}
          onChange={(event) => onGo(Number(event.target.value))}
        >
          {outline.map((item) => (
            <option key={item.index} value={item.index}>
              {segmentPlace(item)}
              {item.title ? ` · ${item.title}` : ''}
              {item.evidence ? t('viewer.optionEvidence', { count: item.evidence }) : ''}
            </option>
          ))}
        </select>
        <span className="viewer-count">
          {position + 1} / {outline.length}
        </span>
        <button
          type="button"
          aria-label={t('viewer.next')}
          disabled={position >= outline.length - 1}
          onClick={() => go(1)}
        >
          <ChevronRight size={16} aria-hidden="true" />
        </button>
      </div>
      <div className="viewer-tools">
        <div className="viewer-zoom" role="group" aria-label={t('viewer.zoom')}>
          <button
            type="button"
            aria-label={t('viewer.zoomOut')}
            title={t('viewer.zoomOut')}
            disabled={zoom <= 50}
            onClick={() => setZoom((value) => Math.max(50, value - 25))}
          >
            <Minus size={15} aria-hidden="true" />
          </button>
          <output aria-live="polite">{zoom}%</output>
          <button
            type="button"
            aria-label={t('viewer.zoomIn')}
            title={t('viewer.zoomIn')}
            disabled={zoom >= 300}
            onClick={() => setZoom((value) => Math.min(300, value + 25))}
          >
            <Plus size={15} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="viewer-fit"
            onClick={() => {
              setZoom(100);
              if (canvas.current) {
                canvas.current.scrollLeft = 0;
                canvas.current.scrollTop = 0;
              }
            }}
          >
            {t('viewer.fitWidth')}
          </button>
        </div>
        {segment?.blocks.some((b) => b.box) && (
          <label className="segment-lines-toggle">
            <input type="checkbox" checked={lines} onChange={(e) => setLines(e.target.checked)} />
            {t('viewer.showLines')}
          </label>
        )}
        {onFocusSource && (
          <button
            type="button"
            className="viewer-focus"
            aria-pressed={sourceFocused}
            onClick={onFocusSource}
          >
            {sourceFocused ? (
              <Minimize2 size={15} aria-hidden="true" />
            ) : (
              <Maximize2 size={15} aria-hidden="true" />
            )}
            {t(sourceFocused ? 'viewer.showAnalysis' : 'viewer.focusSource')}
          </button>
        )}
      </div>
      {!!segment?.source_locations?.length && (
        <details className="document-source-locations">
          <summary>{t('collection.sourceRows')}</summary>
          <ul>
            {[
              ...new Set(
                segment.source_locations.map(
                  (location) => `${location.path} · ${location.row ?? ''}`,
                ),
              ),
            ].map((location) => (
              <li key={location}>{location}</li>
            ))}
          </ul>
        </details>
      )}
      {outline.length > 1 && (
        <div className="viewer-strip" role="group" aria-label={t('viewer.strip')}>
          {outline.map((item) => (
            <button
              key={item.index}
              type="button"
              aria-label={
                item.evidence
                  ? t('viewer.stripItem', { place: segmentPlace(item), count: item.evidence })
                  : segmentPlace(item)
              }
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
      <div className="viewer-canvas" ref={canvas}>
        {!segment ? (
          <div className="segment loading" aria-hidden="true" />
        ) : (
          <div className="viewer-scaled-page" style={{ width: `${zoom}%` }}>
            <section
              className="segment"
              style={{ zoom: zoom / 100 }}
              aria-label={segmentPlace(segment)}
            >
              <header>
                <span>{segmentPlace(segment)}</span>
                {segment.title && <strong>{segment.title}</strong>}
              </header>
              {segment.image_key ? (
                <div className="segment-page">
                  <PageImage
                    projectId={projectId}
                    documentId={documentId}
                    version={version}
                    segment={segment}
                    marks={own}
                    lines={lines}
                    onPick={onPick}
                  />
                </div>
              ) : (
                // A written document is its own source, shown as written.
                <div className="segment-page">
                  <SourceText
                    text={segment.text}
                    plain={mediaType === 'text/plain' || mediaType === 'text/csv'}
                    marks={own}
                    onPick={onPick}
                  />
                </div>
              )}
              {segment.image_key && (
                // The page is the source; the words read from it are there to check. A claim
                // read from a figure has no box: its words are in the text, so the text opens.
                <details
                  key={`${at}:${litWithoutBox}`}
                  className="segment-read"
                  open={litWithoutBox}
                >
                  <summary>{t('viewer.readText')}</summary>
                  <p className="segment-text">
                    {marked({ start: 0, text: segment.text }, own, onPick)}
                  </p>
                </details>
              )}
            </section>
          </div>
        )}
      </div>
    </div>
  );
}
