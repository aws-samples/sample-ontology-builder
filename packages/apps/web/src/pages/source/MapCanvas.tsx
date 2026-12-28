import { Maximize, Minus, Plus } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

type Camera = { x: number; y: number; zoom: number };
export type Bounds = { x: number; y: number; width: number; height: number };

const MIN_ZOOM = 0.3;
const MAX_ZOOM = 2.5;
const clamp = (zoom: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom));
/** A phone's pane: the picture is fitted closer to its edges, and its words are held up. */
const narrow = (box: { width: number }) => box.width < 480;
/** How much larger than the picture a narrow pane draws its words, so they can be read. */
const wordScale = (box: { width: number }, zoom: number) =>
  narrow(box) ? Math.min(1.6, Math.max(1, 0.8 / zoom)) : 1;

/**
 * The whole picture in view; a tall one (a drilled-in table with many columns) is instead
 * kept readable and starts at its top, to be scrolled.
 */
function fit(box: { width: number; height: number }, bounds: Bounds, whole: boolean): Camera {
  const pad = narrow(box) ? 12 : 28;
  const across = (box.width - pad * 2) / bounds.width;
  const down = (box.height - pad * 2) / bounds.height;
  const readable = whole ? Math.min(across, down) : Math.min(across, 0.8);
  const zoom = clamp(Math.min(1.15, Math.max(Math.min(across, down), readable)));
  const tall = bounds.height * zoom > box.height - pad * 2;
  return {
    zoom,
    x: (box.width - bounds.width * zoom) / 2 - bounds.x * zoom,
    y: (tall ? pad : (box.height - bounds.height * zoom) / 2) - bounds.y * zoom,
  };
}

/** An SVG to drag, scroll and zoom (⌘/Ctrl + scroll, or pinch). Remount it to fit again. */
export function MapCanvas({
  bounds,
  label,
  defs,
  hint,
  overlay,
  whole = false,
  onBackground,
  children,
}: {
  bounds: Bounds;
  /** Fit the whole picture however small, instead of keeping text readable and scrolling. */
  whole?: boolean;
  label: string;
  defs?: ReactNode;
  /** How to use what is shown, under the picture. */
  hint: string;
  /** Laid over the top left corner: where in the map this is. */
  overlay?: ReactNode;
  /** A click on empty space, not the end of a drag. */
  onBackground: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation('concepts');
  const svg = useRef<SVGSVGElement>(null);
  const [box, setBox] = useState({ width: 900, height: 640 });
  const [moved, setMoved] = useState<Camera | null>(null);
  const camera = moved ?? fit(box, bounds, whole);
  // The wheel listener lives outside React and reads the camera as it is now.
  const current = useRef(camera);
  useLayoutEffect(() => {
    current.current = camera;
  });
  const drag = useRef<{ x: number; y: number; from: Camera; moved: boolean } | null>(null);

  useLayoutEffect(() => {
    const element = svg.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width && height) setBox({ width, height });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // React's wheel listener is passive; scrolling the map must not scroll or zoom the page.
  useEffect(() => {
    const element = svg.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const c = current.current;
      if (event.ctrlKey || event.metaKey) {
        const rect = element.getBoundingClientRect();
        const px = event.clientX - rect.left;
        const py = event.clientY - rect.top;
        const zoom = clamp(c.zoom * Math.exp(-event.deltaY * 0.008));
        setMoved({
          zoom,
          x: px - ((px - c.x) * zoom) / c.zoom,
          y: py - ((py - c.y) * zoom) / c.zoom,
        });
      } else {
        setMoved({ ...c, x: c.x - event.deltaX, y: c.y - event.deltaY });
      }
    };
    element.addEventListener('wheel', onWheel, { passive: false });
    return () => element.removeEventListener('wheel', onWheel);
  }, []);

  const zoomBy = (factor: number) => {
    const zoom = clamp(camera.zoom * factor);
    const cx = box.width / 2;
    const cy = box.height / 2;
    setMoved({
      zoom,
      x: cx - ((cx - camera.x) * zoom) / camera.zoom,
      y: cy - ((cy - camera.y) * zoom) / camera.zoom,
    });
  };

  return (
    <div className="knowledge-map">
      {overlay}
      <div className="map-controls">
        <button type="button" aria-label={t('canvas.zoomIn')} onClick={() => zoomBy(1.2)}>
          <Plus size={16} aria-hidden="true" />
        </button>
        <button type="button" aria-label={t('canvas.zoomOut')} onClick={() => zoomBy(1 / 1.2)}>
          <Minus size={16} aria-hidden="true" />
        </button>
        <button type="button" aria-label={t('canvas.fit')} onClick={() => setMoved(null)}>
          <Maximize size={16} aria-hidden="true" />
        </button>
      </div>
      <svg
        ref={svg}
        role="group"
        aria-label={label}
        onPointerDown={(event) => {
          if (event.button !== 0 || (event.target as Element).closest('[data-selectable]')) return;
          drag.current = { x: event.clientX, y: event.clientY, from: camera, moved: false };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={(event) => {
          const active = drag.current;
          if (!active) return;
          const dx = event.clientX - active.x;
          const dy = event.clientY - active.y;
          if (Math.hypot(dx, dy) > 3) active.moved = true;
          if (active.moved)
            setMoved({ ...active.from, x: active.from.x + dx, y: active.from.y + dy });
        }}
        onPointerUp={() => {
          if (drag.current && !drag.current.moved) onBackground();
          drag.current = null;
        }}
      >
        {defs && <defs>{defs}</defs>}
        <g
          transform={`translate(${camera.x} ${camera.y}) scale(${camera.zoom})`}
          style={{ ['--words' as string]: wordScale(box, camera.zoom) }}
        >
          {children}
        </g>
      </svg>
      <p className="map-hint">{hint}</p>
    </div>
  );
}

/** The arrowhead a join ends with, on the table many rows point to. */
/** An edge's head; `hollow`: an open triangle, a kind of the concept it points to. */
export function ArrowMarker({ id, hollow = false }: { id: string; hollow?: boolean }) {
  return (
    <marker
      id={id}
      viewBox="0 0 10 10"
      refX="9"
      refY="5"
      markerWidth="7"
      markerHeight="7"
      orient="auto-start-reverse"
    >
      <path d="M 0 1 L 9 5 L 0 9 z" className={hollow ? 'map-arrow hollow' : 'map-arrow'} />
    </marker>
  );
}
