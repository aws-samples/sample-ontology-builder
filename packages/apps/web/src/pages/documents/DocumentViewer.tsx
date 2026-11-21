import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ChevronLeft,
  ChevronRight,
  Maximize2,
  Maximize,
  Minimize2,
  Minus,
  Plus,
  Sparkles,
} from 'lucide-react';
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import { useTranslation } from 'react-i18next';
import {
  documentsApi,
  isRecording,
  mediaFamily,
  segmentPlace,
  type Box,
  type Evidence,
  type OutlineItem,
  type PageAnalysis,
  type Segment,
} from '../../lib/documents';
import { marked, SourceText } from './SourceText';
import { momentOf, RecordingLines, RecordingPlayer } from './RecordingView';
import { keys } from '../../lib/query-keys';
import { scrollMotion } from '../../components/motion';
import { panelId, tabId, TabList } from '../../components/Tabs';

/** A span of a segment's text to mark, and what picking it opens. */
export type Mark = { evidence: Evidence; id: string; active: boolean };

const place = (box: Box) => ({
  left: `${box.left * 100}%`,
  top: `${box.top * 100}%`,
  width: `${box.width * 100}%`,
  height: `${box.height * 100}%`,
});

/** A page's image (its signed URL), shared by the page, its thumbnail and its figures. */
const pageQuery = (projectId: string, documentId: string, index: number, version?: number) => ({
  queryKey: [...keys.documentPart(projectId, documentId, 'page', index), version ?? 'legacy'],
  queryFn: () => documentsApi.page(projectId, documentId, index, version),
  staleTime: 50 * 60 * 1000, // the URL is signed for an hour
});

export function usePageImage(
  projectId: string,
  documentId: string,
  index: number,
  version?: number,
  enabled = true,
) {
  return useQuery({ ...pageQuery(projectId, documentId, index, version), enabled });
}

/**
 * The page as an image, with what was read on it drawn in place: every mention as a
 * faint box, the chosen claim's words lit; optionally every line the reading found, and
 * a figure the reading picked out.
 */
function PageImage({
  projectId,
  documentId,
  segment,
  marks,
  lines,
  onPick,
  version,
  figure,
  onAspect,
}: {
  projectId: string;
  documentId: string;
  segment: Segment;
  marks: Mark[];
  lines: boolean;
  onPick: (id: string) => void;
  version?: number;
  figure?: Box;
  onAspect?: (heightOverWidth: number) => void;
}) {
  const { t } = useTranslation('documents');
  // A page's image link is signed for a while: one that fails is fetched again once
  // (it may have lapsed) before the page says it has none.
  const [broken, setBroken] = useState<string | null>(null);
  const retried = useRef(false);
  const page = usePageImage(projectId, documentId, segment.index, version);
  if (page.isError || (broken !== null && broken === page.data?.url)) {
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
        draggable={false}
        onLoad={(event) => {
          const { naturalWidth, naturalHeight } = event.currentTarget;
          if (naturalWidth) onAspect?.(naturalHeight / naturalWidth);
        }}
        onError={() => {
          if (retried.current) setBroken(page.data?.url ?? '');
          else {
            retried.current = true;
            void page.refetch();
          }
        }}
      />
      {figure && <span className="segment-figure" style={place(figure)} aria-hidden="true" />}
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

/**
 * What the model read on the page as a whole: a summary, and each figure with its facts,
 * cut out of the page where the reading said it is (`pageUrl`), shown on the page asked.
 */
export function PageReading({
  analysis,
  pageUrl,
  onShowFigure,
}: {
  analysis: PageAnalysis;
  pageUrl?: string;
  onShowFigure?: (box: Box) => void;
}) {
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
          {figure.box && pageUrl && (
            <button
              type="button"
              className="figure-crop-button"
              title={t('reading.figureOnPage')}
              onClick={() => onShowFigure?.(figure.box!)}
            >
              <FigureCrop
                url={pageUrl}
                box={figure.box}
                label={t('reading.figureCrop', { kind: t(`figure.${figureKind(figure.kind)}`) })}
              />
              <span>{t('reading.figureOnPage')}</span>
            </button>
          )}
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

/** The page's reading, its figures cut out of the page's image. */
export function SegmentReading({
  projectId,
  documentId,
  segment,
  version,
  onShowFigure,
}: {
  projectId: string;
  documentId: string;
  segment: Segment;
  version?: number;
  onShowFigure?: (box: Box) => void;
}) {
  const hasFigures = !!segment.analysis?.figures.some((f) => f.box);
  const page = usePageImage(
    projectId,
    documentId,
    segment.index,
    version,
    !!segment.image_key && hasFigures,
  );
  return (
    <PageReading
      analysis={segment.analysis!}
      pageUrl={page.data?.url}
      onShowFigure={onShowFigure}
    />
  );
}

/** A page in the rail: its image once it scrolls into view, else its place and words. */
/** The rail's pieces: an Office file's rendered pages first, then its own text (the same
 * words as the file holds them, read beside the pages) as a group of its own. */
const viewKey = (view: { own: boolean }) => (view.own ? 'own' : 'drawn');

function railGroups(outline: OutlineItem[]) {
  const drawn = outline.filter((item) => item.has_image);
  const own = outline.filter((item) => !item.has_image);
  return drawn.length && own.length
    ? [
        { items: drawn, own: false },
        { items: own, own: true },
      ]
    : [{ items: outline, own: false }];
}

function Thumbnail({
  projectId,
  documentId,
  item,
  version,
}: {
  projectId: string;
  documentId: string;
  item: OutlineItem;
  version?: number;
}) {
  const box = useRef<HTMLSpanElement>(null);
  const [seen, setSeen] = useState(typeof IntersectionObserver === 'undefined');
  useEffect(() => {
    const el = box.current;
    if (!el || seen || !item.has_image) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) setSeen(true);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [seen, item.has_image]);
  const page = usePageImage(projectId, documentId, item.index, version, item.has_image && seen);
  return (
    <span ref={box} className="viewer-thumb" data-image={item.has_image || undefined}>
      {page.data ? (
        <img src={page.data.url} alt="" loading="lazy" draggable={false} />
      ) : (
        <span className="viewer-thumb-text">{item.title || item.summary}</span>
      )}
    </span>
  );
}

/** A figure the reading found, cut out of its page: what the page shows there, as it is. */
export function FigureCrop({ url, box, label }: { url: string; box: Box; label: string }) {
  const [aspect, setAspect] = useState<number | null>(null);
  useEffect(() => {
    const image = new Image();
    image.onload = () =>
      image.naturalWidth &&
      setAspect((image.naturalWidth * box.width) / (image.naturalHeight * box.height));
    image.src = url;
  }, [url, box.width, box.height]);
  if (!aspect || !box.width || !box.height) return null;
  return (
    <span className="figure-crop" style={{ aspectRatio: aspect }} role="img" aria-label={label}>
      <img
        src={url}
        alt=""
        draggable={false}
        style={{
          width: `${100 / box.width}%`,
          left: `${(-box.left / box.width) * 100}%`,
          top: `${(-box.top / box.height) * 100}%`,
        }}
      />
    </span>
  );
}

const ZOOM_MIN = 50;
const ZOOM_MAX = 300;

/**
 * The document one page at a time: a rail of its pages (each with how much evidence it
 * holds), the page with its original image or text and every mention marked. Zoomed with
 * the buttons, Ctrl/⌘ and the wheel, or + − 0; a zoomed page is dragged to move it. The
 * page shown and its neighbours are fetched, the rail's images as they scroll into view.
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
  figure,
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
  /** A figure of the page shown to point out (the reading's, picked in its panel). */
  figure?: Box;
}) {
  const { t } = useTranslation('documents');
  const root = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const [lines, setLines] = useState(false);
  const [zoom, setZoomState] = useState(100);
  const setZoom = (next: number | ((value: number) => number)) =>
    setZoomState((value) => {
      const wanted = typeof next === 'function' ? next(value) : next;
      return Math.round(Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, wanted)));
    });
  const [aspect, setAspect] = useState<number | null>(null);
  const queryClient = useQueryClient();
  // An Office file's rendered pages and its own text are two views of it, a tab each:
  // the one shown is the one the piece read is of, and moving stays within it.
  const views = useMemo(() => railGroups(outline), [outline]);
  const viewsId = useId();
  const view = views.find((v) => v.items.some((item) => item.index === at)) ?? views[0];
  const shown = view.items;
  const lastOf = useRef<Record<string, number>>({});
  useEffect(() => {
    lastOf.current[viewKey(view)] = at;
  }, [at, view]);
  const presentation = mediaFamily(mediaType) === 'slides';
  const position = shown.findIndex((item) => item.index === at);
  // A presentation's rendered pages are its slides.
  const railPlace = (item: Pick<OutlineItem, 'kind' | 'page' | 'index' | 'start_s' | 'end_s'>) =>
    item.kind === 'page' && presentation && item.page !== null
      ? t('place.slide', { number: item.page })
      : segmentPlace(item);
  const go = (step: number) => {
    const next = shown[position + step];
    if (next) onGo(next.index);
  };
  const own = marks.filter((m) => m.evidence.segment === at);
  const active = own.find((m) => m.active);
  const target = active ? `${active.evidence.segment}:${active.evidence.start}` : '';
  // A recording plays beside its transcript; a claim chosen in it is cued to its line.
  const recording = isRecording(mediaType);
  const player = useRef<HTMLMediaElement>(null);
  const spoken = segment && (segment.kind === 'audio' || segment.kind === 'video');
  const play = (seconds: number) => {
    const media = player.current;
    if (!media) return;
    media.currentTime = seconds;
    void media.play().catch(() => {});
  };
  useEffect(() => {
    if (!spoken || !active || !segment || !player.current) return;
    const moment = momentOf(segment, active.evidence.start);
    if (moment !== null) player.current.currentTime = moment;
    // Cued when the claim chosen changes, not as the page's marks are drawn again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target, spoken]);
  useEffect(() => {
    if (!target || !segment) return;
    // On a page image the lit box shows where it is; in text, the lit words.
    const found =
      root.current?.querySelector('.segment-box[data-first="true"]') ??
      root.current?.querySelector('mark[data-first="true"]');
    found?.scrollIntoView({ block: 'center', behavior: scrollMotion() });
  }, [target, segment]);
  const litWithoutBox = own.some((m) => m.active && !m.evidence.box);
  // The pages before and after are fetched ahead, so turning a page shows it at once.
  useEffect(() => {
    for (const step of [-1, 1]) {
      const near = shown[position + step];
      if (near?.has_image)
        void queryClient.prefetchQuery(pageQuery(projectId, documentId, near.index, version));
    }
  }, [queryClient, shown, position, projectId, documentId, version]);
  // Ctrl/⌘ and the wheel zoom the page where the pointer is (not the browser's page).
  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const wheel = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      setZoom((value) => value * (event.deltaY < 0 ? 1.1 : 1 / 1.1));
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, []);
  useEffect(() => {
    if (!figure) return;
    root.current
      ?.querySelector('.segment-figure')
      ?.scrollIntoView({ block: 'center', behavior: scrollMotion() });
  }, [figure]);
  // A zoomed page is dragged to move it; a click on a mark stays a click.
  const drag = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const startDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const el = canvas.current;
    if (!el || zoom <= 100 || event.button !== 0) return;
    if ((event.target as HTMLElement).closest('button, a, input, details, mark')) return;
    drag.current = { x: event.clientX, y: event.clientY, left: el.scrollLeft, top: el.scrollTop };
    el.setPointerCapture(event.pointerId);
    el.dataset.dragging = 'true';
  };
  const moveDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const el = canvas.current;
    if (!el || !drag.current) return;
    el.scrollLeft = drag.current.left - (event.clientX - drag.current.x);
    el.scrollTop = drag.current.top - (event.clientY - drag.current.y);
  };
  const endDrag = () => {
    drag.current = null;
    if (canvas.current) delete canvas.current.dataset.dragging;
  };
  // The whole page in view: as wide as the canvas lets its height fit.
  const fitPage = () => {
    const el = canvas.current;
    if (!el || !aspect) return;
    const room = (el.clientHeight - 80) / (el.clientWidth - 32);
    setZoom(Math.min(100, (room / aspect) * 100));
    el.scrollLeft = 0;
    el.scrollTop = 0;
  };

  return (
    <div
      ref={root}
      className="document-viewer"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === 'ArrowRight') go(1);
        if (event.key === 'ArrowLeft') go(-1);
        if (event.key === '+' || event.key === '=') setZoom((value) => value + 25);
        if (event.key === '-') setZoom((value) => value - 25);
        if (event.key === '0') setZoom(100);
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
          {shown.map((item) => (
            <option key={item.index} value={item.index}>
              {view.own && item.kind === 'section' && item.title ? '' : railPlace(item)}
              {item.title && !(view.own && item.kind === 'section') ? ' · ' : ''}
              {item.title}
              {item.evidence ? t('viewer.optionEvidence', { count: item.evidence }) : ''}
            </option>
          ))}
        </select>
        <span className="viewer-count">
          {position + 1} / {shown.length}
        </span>
        <button
          type="button"
          aria-label={t('viewer.next')}
          disabled={position >= shown.length - 1}
          onClick={() => go(1)}
        >
          <ChevronRight size={16} aria-hidden="true" />
        </button>
      </div>
      <div className="viewer-tools">
        <div
          className="viewer-zoom"
          role="group"
          aria-label={t('viewer.zoom')}
          title={t('viewer.zoomHint')}
        >
          <button
            type="button"
            aria-label={t('viewer.zoomOut')}
            title={t('viewer.zoomOut')}
            disabled={zoom <= ZOOM_MIN}
            onClick={() => setZoom((value) => value - 25)}
          >
            <Minus size={15} aria-hidden="true" />
          </button>
          <output aria-live="polite">{zoom}%</output>
          <button
            type="button"
            aria-label={t('viewer.zoomIn')}
            title={t('viewer.zoomIn')}
            disabled={zoom >= ZOOM_MAX}
            onClick={() => setZoom((value) => value + 25)}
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
          {segment?.image_key && (
            <button
              type="button"
              className="viewer-fit"
              title={t('viewer.fitPage')}
              disabled={!aspect}
              onClick={fitPage}
            >
              <Maximize size={13} aria-hidden="true" />
              {t('viewer.fitPage')}
            </button>
          )}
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
      {recording && (
        <RecordingPlayer
          ref={player}
          projectId={projectId}
          documentId={documentId}
          mediaType={mediaType}
        />
      )}
      <div className="viewer-stage" data-rail={shown.length > 1 || views.length > 1 || undefined}>
        {(shown.length > 1 || views.length > 1) && (
          <nav className="viewer-strip viewer-rail" aria-label={t('viewer.strip')}>
            {views.length > 1 && (
              // The file's two views, small at the rail's top: its pages, its own text.
              <TabList
                className="viewer-views"
                label={t('viewer.views')}
                idBase={viewsId}
                tabs={views.map(viewKey)}
                value={viewKey(view)}
                onChange={(key) => {
                  const chosen = views.find((v) => viewKey(v) === key)!;
                  if (chosen === view) return;
                  const back = lastOf.current[key];
                  onGo(
                    chosen.items.some((item) => item.index === back)
                      ? back!
                      : chosen.items[0].index,
                  );
                }}
                render={(key) => {
                  const v = views.find((each) => viewKey(each) === key)!;
                  const count = v.items.reduce((sum, item) => sum + item.evidence, 0);
                  const name = t(
                    v.own ? 'viewer.ownText' : presentation ? 'viewer.slides' : 'viewer.pages',
                  );
                  const said = count ? t('viewer.viewCount', { name, count }) : name;
                  return (
                    <>
                      <span aria-hidden="true" title={said}>
                        {v.own ? t('viewer.ownTextShort') : name}
                      </span>
                      <span className="visually-hidden">{said}</span>
                    </>
                  );
                }}
              />
            )}
            {shown.map((item) => (
              <button
                key={item.index}
                type="button"
                aria-label={
                  item.evidence
                    ? t('viewer.stripItem', { place: railPlace(item), count: item.evidence })
                    : railPlace(item)
                }
                aria-current={item.index === at || undefined}
                data-evidence={item.evidence > 0}
                data-lit={
                  marks.some((m) => m.active && m.evidence.segment === item.index) || undefined
                }
                title={item.summary || item.title || railPlace(item)}
                onClick={() => onGo(item.index)}
              >
                <Thumbnail
                  projectId={projectId}
                  documentId={documentId}
                  item={item}
                  version={version}
                />
                <span className="viewer-thumb-place">
                  {/* A section of the file's own text is named by its card's title. */}
                  {view.own && item.kind === 'section' ? '' : railPlace(item)}
                  {item.evidence > 0 && <span className="viewer-thumb-count">{item.evidence}</span>}
                </span>
              </button>
            ))}
          </nav>
        )}
        <div
          className="viewer-canvas"
          {...(views.length > 1 && {
            role: 'tabpanel',
            id: panelId(viewsId, viewKey(view)),
            'aria-labelledby': tabId(viewsId, viewKey(view)),
          })}
          ref={canvas}
          data-zoomed={zoom > 100 || undefined}
          onPointerDown={startDrag}
          onPointerMove={moveDrag}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
        >
          {!segment ? (
            <div className="segment loading" aria-hidden="true" />
          ) : (
            <div className="viewer-scaled-page" style={{ width: `${zoom}%` }}>
              <section
                className="segment"
                style={{ zoom: zoom / 100 }}
                aria-label={railPlace(segment)}
              >
                <header>
                  <span>{railPlace(segment)}</span>
                  {segment.title && <strong>{segment.title}</strong>}
                </header>
                {spoken ? (
                  <div className="segment-page">
                    <RecordingLines segment={segment} marks={own} onPick={onPick} onPlay={play} />
                  </div>
                ) : segment.image_key ? (
                  <div className="segment-page">
                    <PageImage
                      key={segment.index}
                      projectId={projectId}
                      documentId={documentId}
                      version={version}
                      segment={segment}
                      marks={own}
                      lines={lines}
                      onPick={onPick}
                      figure={figure}
                      onAspect={setAspect}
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
    </div>
  );
}
