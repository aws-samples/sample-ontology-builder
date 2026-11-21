import { touchesDialog } from '../../components/useAmbient';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { StewardChat, type StewardStart } from './StewardChat';

type Place = { x: number; y: number };

const STORED = 'knoria-steward-place';
const PANEL = { width: 440, height: 640 };
const BUBBLE = 56;
const MARGIN = 12;

function kept(): Place | null {
  try {
    const place = JSON.parse(localStorage.getItem(STORED) ?? 'null') as Place | null;
    return place && Number.isFinite(place.x) && Number.isFinite(place.y) ? place : null;
  } catch {
    return null;
  }
}

type Box = { left: number; top: number; right: number; bottom: number };

const WINDOW = (): Box => ({ left: 0, top: 0, right: innerWidth, bottom: innerHeight });

/**
 * Where the dock may be: the window, or inside a dialog's box while it lives in one, so
 * the dialog never scrolls to show it and nothing of it is cut off.
 */
function boundsOf(host: HTMLElement): Box {
  if (host === document.body) return WINDOW();
  const box = host.getBoundingClientRect();
  return { left: box.left, top: box.top, right: box.right, bottom: box.bottom };
}

/** A place kept inside `bounds` for something `width` by `height`. */
function inside(place: Place, width: number, height: number, bounds: Box = WINDOW()): Place {
  const x = Math.max(bounds.left + MARGIN, bounds.right - width - MARGIN);
  const y = Math.max(bounds.top + MARGIN, bounds.bottom - height - MARGIN);
  return {
    x: Math.min(Math.max(bounds.left + MARGIN, place.x), x),
    y: Math.min(Math.max(bounds.top + MARGIN, place.y), y),
  };
}

/**
 * Where the dock can be used: a modal dialog makes everything outside it inert, so while
 * one is open the dock lives inside the topmost one; otherwise in the page.
 */
/** The topmost modal dialog open, or the page. */
const topmost = (): HTMLElement =>
  [...document.querySelectorAll<HTMLDialogElement>('dialog[open]')]
    .filter((d) => d.matches(':modal'))
    .at(-1) ?? document.body;

function useHost(): HTMLElement {
  const [host, setHost] = useState<HTMLElement>(() => topmost());
  useEffect(() => {
    // Only a dialog's own changes move the dock: every other insertion (a table drawn, a
    // streamed token) used to query the page for open dialogs.
    const observer = new MutationObserver((changes) => {
      if (changes.some(touchesDialog)) setHost(topmost());
    });
    observer.observe(document.body, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['open'],
    });
    return () => observer.disconnect();
  }, []);
  return host;
}

/**
 * Drags by a handle: moves `place` with the pointer, and tells whether it moved at all
 * (a press that did not move is a click).
 */
function useDrag(
  place: Place,
  size: { width: number; height: number },
  bounds: () => Box,
  onMove: (p: Place) => void,
) {
  const moved = useRef(false);
  // A drag under way, ended on unmount too: its listeners never outlive the dock.
  const stop = useRef<(() => void) | null>(null);
  useEffect(() => () => stop.current?.(), []);
  const start = (event: ReactPointerEvent) => {
    if (event.button !== 0) return;
    // A control inside the handle keeps its click; the handle itself may be a button.
    const control = (event.target as HTMLElement).closest('button, select, a, input, textarea');
    if (control && control !== event.currentTarget) return;
    const from = { x: event.clientX - place.x, y: event.clientY - place.y };
    const origin = { x: event.clientX, y: event.clientY };
    moved.current = false;
    const move = (e: PointerEvent) => {
      if (Math.hypot(e.clientX - origin.x, e.clientY - origin.y) > 4) moved.current = true;
      if (moved.current) {
        onMove(
          inside(
            { x: e.clientX - from.x, y: e.clientY - from.y },
            size.width,
            size.height,
            bounds(),
          ),
        );
      }
    };
    // Ended by its release, or by a touch or pen the system takes back (pointercancel).
    const up = () => {
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', up);
      removeEventListener('pointercancel', up);
      stop.current = null;
    };
    stop.current?.();
    stop.current = up;
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
    addEventListener('pointercancel', up);
  };
  return { start, moved };
}

type Opened = { start: StewardStart; key: number };

const Steward = createContext<(start?: StewardStart) => void>(() => {});

/** Opens the knowledge steward, about something when given. */
export const useSteward = () => useContext(Steward);

/**
 * The knowledge steward, one per project, above whatever is on screen: moved by its
 * header anywhere in the window, folded to a round mark and unfolded again. The
 * conversation stays while it is folded, and while it moves in and out of a dialog.
 */
export function StewardDock({
  projectId,
  canEdit,
  children,
}: {
  projectId: string;
  canEdit: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation('project');
  const [opened, setOpened] = useState<Opened | null>(null);
  const [folded, setFolded] = useState(false);
  const [chatId, setChatId] = useState<string | null>(null);
  const [place, setPlace] = useState<Place>(
    () =>
      kept() ?? {
        x: innerWidth - PANEL.width - 24,
        y: Math.max(MARGIN, innerHeight - PANEL.height - 24),
      },
  );
  // Never larger than where it lives, so nothing of it is cut off on a small window.
  const [room, setRoom] = useState(() => ({ width: innerWidth, height: innerHeight }));
  const panel = {
    width: Math.min(PANEL.width, room.width - MARGIN * 2),
    height: Math.min(PANEL.height, room.height - MARGIN * 2),
  };
  const size = folded ? { width: BUBBLE, height: BUBBLE } : panel;
  const move = useCallback((next: Place) => {
    setPlace(next);
    localStorage.setItem(STORED, JSON.stringify(next));
  }, []);
  const host = useHost();
  // Where the steward was opened: the page, or the window it was asked for in. A window
  // opened over that does not bring it along: while one is, the steward is out of sight
  // (its conversation kept), and it is back as it was when that window closes. The window
  // it was opened in closed, it is back on the page.
  const [home, setHome] = useState<HTMLElement>(() => document.body);
  const where =
    home !== document.body && home.isConnected && (home as HTMLDialogElement).open
      ? home
      : document.body;
  const away = host !== where;
  const drag = useDrag(place, size, () => boundsOf(where), move);
  // Inside a dialog, a fixed box is placed from the dialog's box, not the window's.
  const probe = useRef<HTMLSpanElement>(null);
  const [origin, setOrigin] = useState<Place>({ x: 0, y: 0 });
  useLayoutEffect(() => {
    const measure = () => {
      const box = probe.current?.getBoundingClientRect();
      if (box) setOrigin({ x: box.left, y: box.top });
    };
    measure();
    // A dialog that opens with an animation settles after it.
    const settled = setTimeout(measure, 450);
    addEventListener('resize', measure);
    return () => {
      clearTimeout(settled);
      removeEventListener('resize', measure);
    };
  }, [where, opened, folded]);
  // Kept inside where it lives: moving into a dialog brings it within the dialog.
  useEffect(() => {
    const keep = () => {
      const bounds = boundsOf(where);
      setRoom({ width: bounds.right - bounds.left, height: bounds.bottom - bounds.top });
      setPlace((p) => inside(p, size.width, size.height, bounds));
    };
    keep();
    const settled = setTimeout(keep, 450);
    addEventListener('resize', keep);
    return () => {
      clearTimeout(settled);
      removeEventListener('resize', keep);
    };
  }, [size.width, size.height, where, opened]);

  const open = useCallback((start: StewardStart = {}) => {
    setOpened((current) => ({ start, key: (current?.key ?? 0) + 1 }));
    setHome(topmost());
    setChatId(null);
    setFolded(false);
  }, []);
  const value = useMemo(() => open, [open]);
  const at = { left: place.x - origin.x, top: place.y - origin.y };

  return (
    <Steward.Provider value={value}>
      {children}
      {opened &&
        createPortal(
          <div className="steward-layer" hidden={away}>
            <span ref={probe} className="steward-probe" aria-hidden="true" />
            {folded && (
              <button
                type="button"
                className="steward-bubble"
                style={at}
                aria-label={t('steward.unfold')}
                title={t('steward.name')}
                onPointerDown={drag.start}
                onClick={() => {
                  if (!drag.moved.current) setFolded(false);
                }}
              >
                <img src="/brand-mark.svg" alt="" draggable={false} />
              </button>
            )}
            {/* Folded, the conversation keeps going: a turn under way still arrives. */}
            <div className="steward-dock" hidden={folded} style={{ ...at, ...panel }}>
              <StewardChat
                key={opened.key}
                projectId={projectId}
                start={opened.start}
                canEdit={canEdit}
                chatId={chatId}
                onChatId={setChatId}
                onDragStart={drag.start}
                onFold={() => setFolded(true)}
                onClose={() => setOpened(null)}
              />
            </div>
          </div>,
          where,
        )}
    </Steward.Provider>
  );
}
