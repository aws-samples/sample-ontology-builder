import { lazy, Suspense, type ReactNode } from 'react';

const MarkdownRender = lazy(() => import('./markdown-render'));

/**
 * A model's markdown (markdown-render.tsx draws it, and decides what of it may be
 * followed or fetched). Its parser comes on its own, the first time one is shown; until
 * then the words are there as they were written, as plain text.
 */
export function ModelMarkdown({ text, fallback }: { text: string; fallback?: ReactNode }) {
  return (
    <Suspense fallback={fallback ?? <p className="model-md-waiting">{text}</p>}>
      <MarkdownRender text={text} />
    </Suspense>
  );
}
