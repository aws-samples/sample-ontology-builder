import { useCallback, useLayoutEffect, useRef, useState } from 'react';

const MIN_BODY_HEIGHT = 120;
const PREFERRED_CARD_HEIGHT = 440;
/** The active question or the review, not one drawn only for its height. */
const PANEL = '.scope-selection-panel:not([data-choice-size])';

/** Keep wizard controls in place while each question or review scrolls independently. */
export function useChoiceLayout(
  activeKey: string,
  enabled = true,
  options: {
    preferredHeight?: number;
    /** The questions it steps through: it is as tall as the longest of them, not a set height. */
    items?: string;
    /** Their answers looked over: read in the height the questions have, however long it is. */
    reviewing?: boolean;
  } = {},
) {
  const { preferredHeight = PREFERRED_CARD_HEIGHT, items } = options;
  const [card, setCard] = useState<HTMLElement | null>(null);
  // While it asks for its questions' heights, each is drawn once beside the active one
  // ([data-choice-size]), out of sight.
  const [sizing, setSizing] = useState(false);
  const layout = useRef<(() => void) | null>(null);
  const latest = useRef(options);
  const attach = useCallback((node: HTMLElement | null) => setCard(node), []);
  const fitContent = items !== undefined;

  useLayoutEffect(() => {
    latest.current = options;
  });

  useLayoutEffect(() => {
    if (!card || !enabled) return;
    const thread = card.closest<HTMLElement>('.question-thread');
    const view = card.ownerDocument.defaultView;
    if (!thread || !view) return;
    let observedPanel: HTMLElement | null = null;
    let fitted: { width: number; height: number; items?: string } | undefined;

    const updateScrollContainment = () => {
      const panel = card.querySelector<HTMLElement>(PANEL);
      if (!panel) return;
      const scrollable = panel.scrollHeight > panel.clientHeight + 1;
      panel.toggleAttribute('data-choice-scrollable', scrollable);
      // Which edge has more past it: only that one fades (nothing dimmed at rest).
      panel.toggleAttribute('data-choice-above', scrollable && panel.scrollTop > 1);
      panel.toggleAttribute(
        'data-choice-below',
        scrollable && panel.scrollTop + panel.clientHeight < panel.scrollHeight - 1,
      );
    };
    const scrolled = (event: Event) => {
      if ((event.target as HTMLElement).classList?.contains('scope-selection-panel'))
        updateScrollContainment();
    };
    card.addEventListener('scroll', scrolled, true);

    // All of the active question or review, scrolled past or not.
    const needed = (panel: HTMLElement) => {
      const last = panel.lastElementChild;
      return last
        ? last.getBoundingClientRect().bottom -
            panel.getBoundingClientRect().top +
            panel.scrollTop +
            (parseFloat(view.getComputedStyle(last).marginBottom) || 0) +
            (parseFloat(view.getComputedStyle(panel).paddingBottom) || 0)
        : 0;
    };

    const measure = () => {
      const panel = card.querySelector<HTMLElement>(PANEL);
      // Detached/hidden cards and DOM-only tests have no usable layout yet.
      if (!panel || thread.clientHeight <= 0 || card.getBoundingClientRect().height <= 0)
        return false;
      if (panel !== observedPanel) {
        if (observedPanel) observer?.unobserve(observedPanel);
        observedPanel = panel;
        observer?.observe(panel);
      }
      const style = view.getComputedStyle(thread);
      const inset =
        (parseFloat(style.scrollPaddingTop) || 0) + (parseFloat(style.scrollPaddingBottom) || 0);
      const chrome = card.getBoundingClientRect().height - panel.getBoundingClientRect().height;
      const tabs = card.querySelector<HTMLElement>('[role="tablist"]');
      const footer = card.querySelector<HTMLElement>('.scope-selection-footer');
      const controls =
        (tabs?.getBoundingClientRect().height ?? 0) + (footer?.getBoundingClientRect().height ?? 0);
      // Keep the focused tab and the footer together on short screens, with at
      // least a few readable lines in the independently scrolling body.
      const minimumBody = Math.max(
        72,
        Math.min(MIN_BODY_HEIGHT, thread.clientHeight - inset - controls),
      );
      // As tall from the start as the longest question, so the footer never moves under the
      // pointer from one to the next. Only what opens in one of them (the field for one's own
      // words, and what is written in it) makes it taller; the review never does.
      if (fitContent) {
        const { items, reviewing } = latest.current;
        const width = card.clientWidth;
        const sizes = [...card.querySelectorAll('[data-choice-size]')];
        const reflowed = !fitted || Math.abs(fitted.width - width) > 1;
        if (sizes.length) {
          const longest = Math.max(...sizes.map((item) => item.getBoundingClientRect().height));
          const before = reflowed ? 0 : fitted!.height;
          fitted = { width, items, height: Math.max(before, chrome + longest) };
          setSizing(false);
        } else if (reflowed || fitted!.items !== items) setSizing(true);
        fitted ??= { width, height: 0 };
        if (!reviewing) fitted.height = Math.max(fitted.height, chrome + needed(panel));
      }
      const available = Math.min(thread.clientHeight - inset, fitted?.height ?? preferredHeight);
      const height = `${Math.ceil(Math.max(available, chrome + minimumBody))}px`;
      if (card.style.getPropertyValue('--choice-layout-height') !== height)
        card.style.setProperty('--choice-layout-height', height);
      if (!card.hasAttribute('data-choice-layout')) card.dataset.choiceLayout = '';
      updateScrollContainment();
      return true;
    };
    const revealControls = () => {
      const footer = card.querySelector<HTMLElement>('.scope-selection-footer');
      if (!footer) return;
      const outer = thread.getBoundingClientRect();
      const controls = footer.getBoundingClientRect();
      const style = view.getComputedStyle(thread);
      const top = outer.top + thread.clientTop + (parseFloat(style.scrollPaddingTop) || 0);
      const bottom =
        outer.top +
        thread.clientTop +
        thread.clientHeight -
        (parseFloat(style.scrollPaddingBottom) || 0);
      // Move only the conversation, never the page. Very short screens can keep
      // a readable body and let the title scroll slightly above the conversation.
      let delta =
        controls.bottom > bottom + 1
          ? controls.bottom - bottom
          : controls.top < top - 1
            ? controls.top - top
            : 0;
      const focused = card.ownerDocument.activeElement;
      if (
        focused instanceof HTMLElement &&
        card.contains(focused) &&
        focused.matches(':focus-visible')
      ) {
        const bounds = focused.getBoundingClientRect();
        if (bounds.height <= thread.clientHeight) {
          const visibleTop = outer.top + thread.clientTop;
          const visibleBottom = visibleTop + thread.clientHeight;
          // On very short panes, the scroll-padding margin must not push the
          // focused tab or input outside the actual visible conversation.
          delta = Math.max(bounds.bottom - visibleBottom, Math.min(bounds.top - visibleTop, delta));
        }
      }
      if (Math.abs(delta) > 1) thread.scrollTop += delta;
    };
    const fit = () => {
      if (measure()) revealControls();
    };
    layout.current = fit;
    const observer: ResizeObserver | undefined =
      typeof ResizeObserver === 'undefined' ? undefined : new ResizeObserver(fit);
    observer?.observe(thread);
    observer?.observe(card);
    // What opens, closes or is written in it: whether its body scrolls and which edge fades,
    // and the controls in view where it grew. Nothing else moves the conversation.
    const changed = () => {
      const before = card.style.getPropertyValue('--choice-layout-height');
      if (fitContent) measure();
      else updateScrollContainment();
      if (card.style.getPropertyValue('--choice-layout-height') !== before) revealControls();
    };
    const content =
      typeof MutationObserver === 'undefined' ? undefined : new MutationObserver(changed);
    content?.observe(card, {
      childList: true,
      characterData: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['style', 'class', 'hidden', 'open', 'data-text'],
    });
    fit();
    // The parent's initial choice reveal runs after layout effects. Once it has
    // positioned the card, keep controls reachable on short conversation panes.
    const frame = view.requestAnimationFrame?.(fit);
    return () => {
      if (frame !== undefined) view.cancelAnimationFrame?.(frame);
      observer?.disconnect();
      content?.disconnect();
      card.removeEventListener('scroll', scrolled, true);
      observedPanel?.removeAttribute('data-choice-scrollable');
      observedPanel?.removeAttribute('data-choice-above');
      observedPanel?.removeAttribute('data-choice-below');
      if (layout.current === fit) layout.current = null;
      delete card.dataset.choiceLayout;
      card.style.removeProperty('--choice-layout-height');
    };
  }, [card, enabled, preferredHeight, fitContent]);

  // Their heights are read as soon as they are drawn, before the card is painted.
  useLayoutEffect(() => {
    if (sizing) layout.current?.();
  }, [sizing]);

  useLayoutEffect(() => {
    if (!card || !enabled) return;
    const panel = card.querySelector<HTMLElement>(PANEL);
    if (panel) panel.scrollTop = 0;
    const selected = card.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
    const strip = selected?.closest<HTMLElement>('[role="tablist"]');
    if (selected && strip) {
      const item = selected.getBoundingClientRect();
      const start = strip.getBoundingClientRect().left + strip.clientLeft;
      const end = start + strip.clientWidth;
      // Footer navigation changes the selected step without moving focus. Reveal
      // only its horizontal strip; scrollIntoView would also move the page.
      if (item.left < start) strip.scrollLeft += item.left - start;
      else if (item.right > end) strip.scrollLeft += item.right - end;
    }
    // Keep the fixed height between tabs so a temporary auto-height layout cannot
    // clamp the outer scroll position before the next panel is measured.
    layout.current?.();
  }, [activeKey, card, enabled]);

  return { attach, sizing: sizing && enabled };
}
