import { useEffect, useRef } from 'react';
import {
  beginResponseTiming,
  recordResponseDisplay,
  reportResponseTiming,
  responseBackgrounded,
} from '../../lib/responseTiming';

const visible = (node: Element) =>
  node.getClientRects().length > 0 && !node.closest('[hidden], [aria-hidden="true"]');
const digest = (value: string) => {
  let hash = 0;
  for (let index = 0; index < value.length; index++)
    hash = (hash * 31 + value.charCodeAt(index)) | 0;
  return hash;
};

/** Measure actual displayed content, not the arrival of a server-ready event.
 * Timer changes and network heartbeats never count as meaningful feedback. */
export function useResponseTiming(
  id: string,
  running: boolean,
  finished: boolean,
  project?: string,
  turn?: string,
) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const root = ref.current;
    if (!root || (!running && !finished)) return;
    if (running) beginResponseTiming(id, 'resume');
    let frame = 0;
    const sample = () => {
      frame = 0;
      if (document.visibilityState === 'hidden' || !visible(root)) return;
      const prose = [...root.querySelectorAll('.agent-prose')].filter(
        (node) => visible(node) && Boolean(node.textContent?.trim()),
      );
      const plans = [...root.querySelectorAll('[data-current-calculation]')].filter(visible);
      const steps = [...root.querySelectorAll('[data-response-step]')].filter(
        (node) =>
          visible(node) &&
          !['', 'understanding'].includes(node.getAttribute('data-response-step') ?? ''),
      );
      const results = [
        ...root.querySelectorAll('[data-certified-result], [data-calculation-preview]'),
      ].filter(
        (node) =>
          visible(node) &&
          Boolean(
            node.querySelector('.qa-answer, .calculation-preview-result')?.textContent?.trim(),
          ),
      );
      // That a result is on its way, and how: each has its place before it comes.
      const places = [...root.querySelectorAll('[data-place]')].filter(visible);
      const parts = [
        ...prose.map((node) => `text:${digest(node.textContent ?? '')}`),
        ...plans.map(
          (node) =>
            `plan:${node.getAttribute('data-plan-revision')}:${digest(node.textContent ?? '')}`,
        ),
        ...steps.map(
          (node) =>
            `step:${node.getAttribute('data-response-step')}:${node.getAttribute('data-response-sequence')}`,
        ),
        ...places.map((node) => {
          const state = node.querySelector('[data-state]')?.getAttribute('data-state');
          return `place:${node.getAttribute('data-place')}:${state}`;
        }),
        ...results.map((node) => `result:${node.getAttribute('data-result-id')}`),
      ];
      recordResponseDisplay(id, parts.join('|'), results.length > 0, finished);
      if (finished && project && turn) reportResponseTiming(id, project, turn);
    };
    const schedule = () => {
      if (document.visibilityState === 'hidden') responseBackgrounded(id);
      if (!frame) frame = requestAnimationFrame(sample);
    };
    const observer = new MutationObserver(schedule);
    observer.observe(root, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
      attributeFilter: [
        'data-response-step',
        'data-response-sequence',
        'data-plan-revision',
        'data-plan-attempt',
        'data-certified-result',
        'hidden',
        'aria-hidden',
      ],
    });
    document.addEventListener('visibilitychange', schedule);
    schedule();
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      document.removeEventListener('visibilitychange', schedule);
    };
  }, [id, running, finished, project, turn]);
  return ref;
}
