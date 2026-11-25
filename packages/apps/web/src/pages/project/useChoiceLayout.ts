import { useCallback, useLayoutEffect, useRef, useState } from 'react';

const MIN_BODY_HEIGHT = 120;
const PREFERRED_CARD_HEIGHT = 440;

/** Keep wizard controls in place while each question or review scrolls independently. */
export function useChoiceLayout(
  activeKey: string,
  enabled = true,
  { preferredHeight = PREFERRED_CARD_HEIGHT, fitContent = false } = {},
) {
  const [card, setCard] = useState<HTMLElement | null>(null);
  const layout = useRef<(() => void) | null>(null);
  const attach = useCallback((node: HTMLElement | null) => setCard(node), []);

  useLayoutEffect(() => {
    if (!card || !enabled) return;
    const thread = card.closest<HTMLElement>('.question-thread');
    const view = card.ownerDocument.defaultView;
    if (!thread || !view) return;
    let observedPanel: HTMLElement | null = null;
    let fitted: { width: number; height: number } | undefined;

    const updateScrollContainment = () => {
      const panel = card.querySelector<HTMLElement>('.scope-selection-panel');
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

    const measure = () => {
      const panel = card.querySelector<HTMLElement>('.scope-selection-panel');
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
      // Size a short card to its content, and keep that height while choosing and
      // reviewing: reflow for a new width; grow for what opens in it (one's own words'
      // field), never shrink back for a new answer, so nothing jumps under the pointer.
      if (fitContent) {
        const last = panel.lastElementChild;
        const contentHeight = last
          ? last.getBoundingClientRect().bottom -
            panel.getBoundingClientRect().top +
            panel.scrollTop +
            (parseFloat(view.getComputedStyle(last).marginBottom) || 0) +
            (parseFloat(view.getComputedStyle(panel).paddingBottom) || 0)
          : 0;
        const wanted = chrome + contentHeight;
        if (!fitted || Math.abs(fitted.width - card.clientWidth) > 1)
          fitted = { width: card.clientWidth, height: wanted };
        else if (wanted > fitted.height + 1) fitted = { ...fitted, height: wanted };
      }
      const available = Math.min(
        thread.clientHeight - inset,
        preferredHeight,
        fitted?.height ?? preferredHeight,
      );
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
    // What opens or closes in it: measured again (a card sized to its content grows for
    // it), else only whether its body scrolls.
    const content =
      typeof MutationObserver === 'undefined'
        ? undefined
        : new MutationObserver(() => {
            if (!fitContent || !measure()) updateScrollContainment();
          });
    content?.observe(card, {
      childList: true,
      characterData: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['style', 'class', 'hidden', 'open'],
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

  useLayoutEffect(() => {
    if (!card || !enabled) return;
    const panel = card.querySelector<HTMLElement>('.scope-selection-panel');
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

  return attach;
}
