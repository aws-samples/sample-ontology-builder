import { AnimatePresence, LayoutGroup, motion, useIsPresent, useReducedMotion } from 'motion/react';
import { X } from 'lucide-react';
import {
  createContext,
  useCallback,
  useContext,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { useSpecular } from './Glass';
import { fade, spring } from './motion';
import './drill.css';

/**
 * Information pulled out a step at a time. A card says the gist; pressed, it opens into a
 * popover that says more; from there one thing is drilled into, and a panel arrives from
 * the side with all of it. One step back at a time: Escape, the scrim, or the close
 * button close the top step only, and the focus returns to what opened it.
 *
 * One drill is open at a time across the page (DrillProvider). The popover and the panel
 * are modal: the page behind is inert while they are open, and Tab stays inside the top
 * one. Motion is sprung (components/motion.ts), and instant for a reader who asks for
 * less of it.
 */
type Open = { id: string; detail: string | null };
type Drills = {
  open: Open | null;
  show: (id: string) => void;
  drill: (detail: string) => void;
  back: () => void;
};

const DrillContext = createContext<Drills | null>(null);

export function DrillProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState<Open | null>(null);
  const value = useMemo<Drills>(
    () => ({
      open,
      show: (id) => setOpen({ id, detail: null }),
      drill: (detail) => setOpen((o) => o && { ...o, detail }),
      back: () => setOpen((o) => (o?.detail ? { ...o, detail: null } : null)),
    }),
    [open],
  );
  return (
    <DrillContext.Provider value={value}>
      <LayoutGroup>{children}</LayoutGroup>
    </DrillContext.Provider>
  );
}

function useDrills(): Drills {
  const drills = useContext(DrillContext);
  if (!drills) throw new Error('A Drill needs a DrillProvider around it.');
  return drills;
}

/** What a popover is given: a way to drill into one of its things. */
export type PopoverProps = { drill: (detail: string) => void };
/** What a panel is given: the thing drilled into, and a way to another. */
export type PanelProps = { detail: string; drill: (detail: string) => void };

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Keeps Tab inside the layer the key was pressed in, and Escape stepping back. */
function trap(onEscape: () => void) {
  return (event: React.KeyboardEvent<HTMLElement>) => {
    const layer = event.currentTarget;
    if (event.key === 'Escape') {
      event.stopPropagation();
      event.preventDefault();
      onEscape();
      return;
    }
    if (event.key !== 'Tab' || !layer) return;
    const items = [...layer.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
      (el) => !el.closest('[inert]'),
    );
    if (!items.length) return;
    const [first, last] = [items[0], items[items.length - 1]];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };
}

/**
 * While a layer is open, the app behind it is inert: not clickable, not in Tab order.
 * A layout effect, so the page is live again before the focus is given back to it (a
 * focus moved into an inert page is lost).
 */
function useInertApp(active: boolean) {
  useLayoutEffect(() => {
    const app = document.getElementById('root');
    if (!active || !app) return;
    app.inert = true;
    return () => {
      app.inert = false;
    };
  }, [active]);
}

/**
 * The layer of an open drill. While it fades out it is already gone for the reader: out
 * of Tab order and not announced, so a closing dialog is never read as open.
 */
function Leaving({ children }: { children: ReactNode }) {
  const present = useIsPresent();
  return (
    <div className="drill-layer" inert={!present} aria-hidden={!present || undefined}>
      {children}
    </div>
  );
}

/** Where the popover sits: beside the card when there is room, else over it. */
function placeBeside(card: DOMRect | null, width: number) {
  const margin = 16;
  if (!card) return { left: (window.innerWidth - width) / 2, top: 96 };
  const right = card.right + margin;
  const left =
    right + width + margin <= window.innerWidth
      ? right
      : Math.max(margin, Math.min(card.left, window.innerWidth - width - margin));
  // The popover may be as tall as its max-height: it starts high enough to end on screen.
  const tall = Math.min(640, window.innerHeight - 120);
  const top = Math.max(margin + 64, Math.min(card.top, window.innerHeight - tall - margin));
  return { left, top };
}

export function Drill({
  id,
  title,
  card,
  popover,
  panel,
  panelTitle,
  width = 420,
  className,
}: {
  id: string;
  /** Names the card, the popover and (unless panelTitle says otherwise) the panel. */
  title: string;
  /** The gist, as the card shows it. */
  card: ReactNode;
  popover: (props: PopoverProps) => ReactNode;
  panel?: (props: PanelProps) => ReactNode;
  panelTitle?: (detail: string) => string;
  width?: number;
  className?: string;
}) {
  const { t } = useTranslation();
  const { open, show, drill, back } = useDrills();
  const isOpen = open?.id === id;
  const detail = isOpen ? open.detail : null;
  const cardRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  // What drilled, to be given the focus back when the panel closes.
  const [drilledFrom, setDrilledFrom] = useState<HTMLElement | null>(null);
  const [cardBox, setCardBox] = useState<DOMRect | null>(null);
  const titleId = useId();
  const gistId = useId();
  const panelTitleId = useId();
  const specular = useSpecular<HTMLButtonElement>();
  useInertApp(isOpen);

  const openIt = () => {
    setCardBox(cardRef.current?.getBoundingClientRect() ?? null);
    show(id);
  };
  const drillInto = useCallback(
    (next: string) => {
      setDrilledFrom(document.activeElement as HTMLElement | null);
      drill(next);
    },
    [drill],
  );

  // Focus follows the step: into the popover when it opens, into the panel when drilled,
  // back to what drilled when the panel closes, and to the card when the popover does.
  const wasOpen = useRef(false);
  const hadPanel = useRef(false);
  useLayoutEffect(() => {
    if (isOpen && !wasOpen.current) {
      requestAnimationFrame(() => popRef.current?.focus());
    }
    if (!isOpen && wasOpen.current) cardRef.current?.focus();
    wasOpen.current = isOpen;
  }, [isOpen]);
  useLayoutEffect(() => {
    const has = detail !== null;
    if (has && !hadPanel.current) requestAnimationFrame(() => panelRef.current?.focus());
    if (!has && hadPanel.current && isOpen) drilledFrom?.focus();
    hadPanel.current = has;
  }, [detail, isOpen, drilledFrom]);

  const place = placeBeside(cardBox, width);
  // The card becomes the popover by one shared shape; for a reader who asks for less
  // motion there is no shape to share, only the step itself.
  const still = useReducedMotion();
  const layoutId = `drill-${id}`;
  const morph = still ? undefined : layoutId;

  return (
    <>
      {isOpen ? (
        // The card's place is kept while it is out as the popover.
        <div
          className={['drill-card-ghost', className].filter(Boolean).join(' ')}
          style={{ height: cardBox?.height }}
          aria-hidden="true"
        />
      ) : (
        <motion.button
          ref={cardRef}
          type="button"
          layoutId={morph}
          transition={spring.morph}
          className={['glass glass-card drill-card', className].filter(Boolean).join(' ')}
          data-refract=""
          aria-haspopup="dialog"
          aria-expanded={false}
          // Named by its title; what it says of it is the description.
          aria-label={title}
          aria-describedby={gistId}
          onPointerMove={specular}
          onClick={openIt}
        >
          <span id={gistId} className="drill-card-gist">
            {card}
          </span>
        </motion.button>
      )}
      {createPortal(
        <AnimatePresence>
          {isOpen && (
            <Leaving key={layoutId}>
              <motion.div
                className="drill-scrim"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={fade()}
                onClick={back}
              />
              <motion.section
                ref={popRef}
                layoutId={morph}
                transition={spring.morph}
                className="glass drill-popover"
                data-strength="strong"
                data-refract=""
                role="dialog"
                aria-modal="true"
                aria-labelledby={titleId}
                tabIndex={-1}
                inert={detail !== null}
                style={{ left: place.left, top: place.top, width }}
                // Leaving, it fades as the card it came from takes its shape back.
                exit={{ opacity: 0, transition: fade(0.18) }}
                animate={
                  detail !== null
                    ? { scale: 0.96, opacity: 0.55, x: -24, filter: 'blur(1px)' }
                    : { scale: 1, opacity: 1, x: 0, filter: 'blur(0px)' }
                }
                onKeyDown={trap(back)}
              >
                <header className="drill-head">
                  <h2 id={titleId}>{title}</h2>
                  <button
                    type="button"
                    className="drill-close"
                    aria-label={t('close')}
                    onClick={back}
                  >
                    <X size={16} aria-hidden="true" />
                  </button>
                </header>
                <motion.div
                  className="drill-body"
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0, transition: { ...fade(0.3), delay: 0.08 } }}
                  exit={{ opacity: 0, transition: fade(0.1) }}
                >
                  {popover({ drill: drillInto })}
                </motion.div>
              </motion.section>
              <AnimatePresence>
                {detail !== null && panel && (
                  <motion.aside
                    ref={panelRef}
                    key={detail}
                    className="glass drill-panel"
                    data-strength="strong"
                    data-refract=""
                    role="dialog"
                    aria-modal="true"
                    aria-labelledby={panelTitleId}
                    tabIndex={-1}
                    initial={{ x: '104%', opacity: 0.6 }}
                    animate={{ x: 0, opacity: 1 }}
                    exit={{ x: '104%', opacity: 0.6 }}
                    transition={spring.panel}
                    onKeyDown={trap(back)}
                  >
                    <header className="drill-head">
                      <h2 id={panelTitleId}>{panelTitle ? panelTitle(detail) : title}</h2>
                      <button
                        type="button"
                        className="drill-close"
                        aria-label={t('close')}
                        onClick={back}
                      >
                        <X size={16} aria-hidden="true" />
                      </button>
                    </header>
                    <div className="drill-body">{panel({ detail, drill: drillInto })}</div>
                  </motion.aside>
                )}
              </AnimatePresence>
            </Leaving>
          )}
        </AnimatePresence>,
        document.body,
      )}
    </>
  );
}
