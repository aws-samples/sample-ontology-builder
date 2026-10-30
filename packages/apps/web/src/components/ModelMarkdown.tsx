import { lazy, memo, Suspense, type ReactNode } from 'react';

const loadMarkdown = () => import('./markdown-render');
const MarkdownRender = lazy(loadMarkdown);

/** Start loading the parser while the question is being processed. */
export function preloadMarkdown() {
  void loadMarkdown().catch(() => {});
}

/**
 * A model's markdown (markdown-render.tsx draws it, and decides what of it may be
 * followed or fetched). Its parser comes on its own, the first time one is shown; until
 * then the words are there as they were written, as plain text.
 */
export const ModelMarkdown = memo(function ModelMarkdown({
  text,
  fallback,
  animate = false,
  stagger = false,
}: {
  text: string;
  fallback?: ReactNode;
  animate?: boolean;
  /** Reveal a newly verified passage progressively; text is already received in full. */
  stagger?: boolean;
}) {
  return (
    <Suspense fallback={fallback ?? <p className="model-md-waiting">{text}</p>}>
      <MarkdownRender text={text} animate={animate} stagger={stagger} />
    </Suspense>
  );
});
