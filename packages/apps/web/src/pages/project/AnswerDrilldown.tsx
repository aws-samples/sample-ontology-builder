import { ArrowLeft } from 'lucide-react';
import { motion, useReducedMotion } from 'motion/react';
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import './answer-drilldown.css';

export type ExploreView =
  'overview' | 'result' | 'knowledge' | 'data' | 'context' | 'evidence' | 'derived' | 'next';

/** Each step occupies the same viewport; visited steps retain their controls and scroll. */
export function AnswerDrilldown({
  view,
  direction,
  pages,
  backLabel,
  onBack,
  actions,
}: {
  view: ExploreView;
  direction: number;
  pages: { id: ExploreView; title: string; content: ReactNode }[];
  backLabel: string;
  onBack: () => void;
  actions: ReactNode;
}) {
  const { t } = useTranslation('project');
  const reduced = useReducedMotion();
  const [visited, setVisited] = useState(() => new Set<ExploreView>(['overview', view]));
  if (!visited.has(view)) setVisited(new Set([...visited, view]));
  const heading = useRef<HTMLHeadingElement>(null);
  const host = useRef<HTMLDivElement>(null);
  const previous = useRef(view);
  useLayoutEffect(() => {
    if (view !== previous.current) {
      if (view === 'overview')
        host.current
          ?.querySelector<HTMLElement>('[data-page="overview"] button')
          ?.focus({ preventScroll: true });
      else heading.current?.focus({ preventScroll: true });
    }
    previous.current = view;
  }, [view]);
  return (
    <div ref={host} className="answer-drilldown" data-view={view}>
      {view !== 'overview' && (
        <nav className="answer-drill-nav" aria-label={t('explorer.drill.navigation')}>
          <button
            type="button"
            onClick={onBack}
            aria-label={t('explorer.drill.back', { page: backLabel })}
          >
            <ArrowLeft size={15} aria-hidden="true" />
            {backLabel}
          </button>
          <h3 ref={heading} tabIndex={-1}>
            {pages.find((page) => page.id === view)?.title}
          </h3>
        </nav>
      )}
      <div className="answer-drill-stage">
        {pages
          .filter((page) => visited.has(page.id))
          .map((page) => (
            <motion.div
              key={page.id}
              className="answer-drill-page"
              data-page={page.id}
              hidden={page.id !== view}
              initial={reduced ? false : { opacity: 0.65, x: direction * 14 }}
              animate={{
                opacity: page.id === view ? 1 : 0.65,
                x: reduced || page.id === view ? 0 : direction * 14,
              }}
              transition={{ duration: reduced ? 0 : 0.18, ease: [0.22, 1, 0.36, 1] }}
            >
              {page.content}
            </motion.div>
          ))}
      </div>
      <div className="answer-drill-actions">{actions}</div>
    </div>
  );
}
