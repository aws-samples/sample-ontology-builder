import { lazy, memo, Suspense, useState, type ComponentType, type ReactNode } from 'react';
import type { CopyNode } from '../lib/copied-answer';
import type { TextMark } from './markdown-marks';

type Renderer = (typeof import('./markdown-render'))['default'];
let loaded: Renderer | undefined;
const loadMarkdown = async () => {
  const module = await import('./markdown-render');
  loaded = module.default;
  return module;
};
const MarkdownRender = lazy(loadMarkdown);

/** Start loading the parser while the question is being processed. */
export function preloadMarkdown() {
  void loadMarkdown().catch(() => {});
}

/** What reads the same markdown into a plain tree, for what is copied out of the screen. */
export async function markdownReader(): Promise<(text: string) => CopyNode[]> {
  return (await loadMarkdown()).markdownTree;
}

/**
 * A model's markdown (markdown-render.tsx draws it, and decides what of it may be
 * followed or fetched). Its parser comes on its own, the first time one is shown; until
 * then the words are there as they were written, as plain text. Where it is here already
 * they come drawn at once: a lazy one would show them as written first all the same.
 */
export const ModelMarkdown = memo(function ModelMarkdown({
  text,
  fallback,
  animate = false,
  stagger = false,
  marks,
  onMark,
  layout: Layout,
}: {
  text: string;
  fallback?: ReactNode;
  animate?: boolean;
  /** Reveal a newly verified passage progressively; text is already received in full. */
  stagger?: boolean;
  /** Spans of the text marked on its words, and what picking one does (markdown-marks). */
  marks?: TextMark[];
  onMark?: (id: string) => void;
  layout?: ComponentType<{ children: ReactNode }>;
}) {
  const [Render] = useState<Renderer | typeof MarkdownRender>(() => loaded ?? MarkdownRender);
  return (
    <Suspense fallback={fallback ?? <p className="model-md-waiting">{text}</p>}>
      <Render
        text={text}
        animate={animate}
        stagger={stagger}
        marks={marks}
        onMark={onMark}
        layout={Layout}
      />
    </Suspense>
  );
});
