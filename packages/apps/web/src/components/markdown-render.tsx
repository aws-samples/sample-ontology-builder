import {
  Children,
  cloneElement,
  createContext,
  Fragment,
  isValidElement,
  useContext,
  useMemo,
  useRef,
  type CSSProperties,
  type ComponentType,
  type ReactNode,
} from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkCjkFriendly from 'remark-cjk-friendly';
import remarkGfm from 'remark-gfm';
import { el, type CopyNode } from '../lib/copied-answer';
import { rehypeMarks, type TextMark } from './markdown-marks';
import { scrollTable, useScrollEdges } from './useScrollEdges';
import './ui.css';
import './streaming-text.css';

// A range written with one tilde ("1월~7월", "314~377건") is a range, not struck-through
// text: only a double tilde (~~like this~~) strikes through (two ranges in one line
// otherwise strike out the words between them).
const GFM = { singleTilde: false };

/**
 * A link's address when it may be followed: absolute http or https only. Anything else is
 * dropped, including relative, protocol-relative, javascript: and data: addresses.
 */
export function followable(url: string): string {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : '';
  } catch {
    return '';
  }
}

/**
 * Markdown a model wrote may carry what a prompt told it to leak. An image would be
 * fetched as soon as it is drawn, with anything in its address, so no image is drawn;
 * only its words are kept. A link is followed only when someone clicks it, and it names
 * the host it goes to. HTML written into it is left out; the words between its tags stay.
 */
const AnimateWords = createContext(false);
type PassageTiming = { length: number; window: number; group: number };
const PassageReveal = createContext<PassageTiming | null>(null);
const graphemes = new Intl.Segmenter(undefined, { granularity: 'grapheme' });

/** Stable keyed spans reveal only newly appended words. Formatting and links remain intact. */
function revealedChildren(
  children: ReactNode,
  passage: PassageTiming | null,
  offset: number,
): ReactNode {
  let count = 0;
  let consumed = 0;
  const words = (nodes: ReactNode, path = ''): ReactNode =>
    Children.map(nodes, (child, index) => {
      const key = `${path}:${index}`;
      if (typeof child === 'string') {
        // Small stable grapheme groups preserve emoji and natural inline wrapping.
        const chars = [...graphemes.segment(child)].map((part) => part.segment);
        const groups: ReactNode[] = [];
        const group = passage?.group ?? 4;
        for (let start = 0; start < chars.length; start += group) {
          const text = chars.slice(start, start + group).join('');
          const delay = passage
            ? Math.round(Math.min(1, (offset + consumed) / passage.length) * passage.window)
            : undefined;
          const style: CSSProperties & { '--word-delay'?: string; '--word-group'?: number } =
            passage ? { '--word-delay': `${delay}ms` } : { '--word-group': Math.min(8, count++) };
          groups.push(
            <span
              key={`${key}:${start}`}
              className={`model-word${passage ? ' model-word-passage' : ''}`}
              style={style}
            >
              {text}
            </span>,
          );
          consumed += text.length;
        }
        return groups;
      }
      if (
        isValidElement<{ children?: ReactNode }>(child) &&
        typeof child.type === 'string' &&
        ['strong', 'em', 'del', 's', 'span'].includes(child.type)
      )
        return cloneElement(child, undefined, words(child.props.children, key));
      return child;
    });
  return words(children);
}

function Prose({ children, offset = 0 }: { children: ReactNode; offset?: number }) {
  const animate = useContext(AnimateWords);
  const passage = useContext(PassageReveal);
  return animate ? revealedChildren(children, passage, offset) : children;
}

/** Keep the native table semantics. Only a table with more columns off screen
 * needs a keyboard stop for horizontal scrolling. */
function MarkdownTable({ children }: { children?: ReactNode }) {
  const table = useRef<HTMLTableElement>(null);
  const edges = useScrollEdges(table);
  return (
    <table
      ref={table}
      onKeyDown={scrollTable}
      tabIndex={edges.left || edges.right ? 0 : undefined}
      data-more-left={edges.left || undefined}
      data-more-right={edges.right || undefined}
    >
      {children}
    </table>
  );
}

const components: Components = {
  table: MarkdownTable,
  p: ({ children, node }) => (
    <p>
      <Prose offset={node?.position?.start.offset}>{children}</Prose>
    </p>
  ),
  li: ({ children, className, node }) => (
    <li className={className}>
      <Prose offset={node?.position?.start.offset}>{children}</Prose>
    </li>
  ),
  img: ({ alt }) => (alt ? <span className="model-md-image">{alt}</span> : null),
  a: ({ href, children }) => {
    const to = href ? followable(href) : '';
    if (!to) return <span>{children}</span>;
    const host = new URL(to).host;
    const said = typeof children === 'string' && children.includes(host);
    return (
      <a href={to} title={to} target="_blank" rel="noopener noreferrer nofollow">
        {children}
        {!said && <span className="model-md-host"> ({host})</span>}
      </a>
    );
  },
};

/**
 * The one place a model's markdown is rendered: tables, lists, emphasis, code. Loaded on
 * its own (ModelMarkdown.tsx), so pages that show none do not carry the markdown parser.
 * Emphasis closes before Korean or Japanese written right after it (remark-cjk-friendly):
 * CommonMark alone leaves `**활성 사용자(DAU)**는` as written, asterisks and all.
 */
const Picked = createContext<((id: string) => void) | null>(null);

/** A marked span of the text (markdown-marks): picked by a click or Enter/Space. */
function MarkedWords({
  id,
  active,
  first,
  children,
}: {
  id: string;
  active: boolean;
  first: boolean;
  children: ReactNode;
}) {
  const pick = useContext(Picked);
  return (
    <mark
      data-active={active}
      data-first={first || undefined}
      role="button"
      tabIndex={0}
      onClick={() => pick?.(id)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          pick?.(id);
        }
      }}
    >
      {children}
    </mark>
  );
}

const marking: Components = {
  ...components,
  mark: ({ node, children }) => (
    <MarkedWords
      id={String(node?.properties?.dataMark ?? '')}
      active={node?.properties?.dataActive === 'true'}
      first={node?.properties?.dataFirst === 'true'}
    >
      {children}
    </MarkedWords>
  ),
};

export default function MarkdownRender({
  text,
  animate = false,
  stagger = false,
  marks,
  onMark,
  layout: Layout,
}: {
  text: string;
  animate?: boolean;
  stagger?: boolean;
  /** Spans of `text` to mark on its words (a document's evidence), and what picks one. */
  marks?: TextMark[];
  onMark?: (id: string) => void;
  layout?: ComponentType<{ children: ReactNode }>;
}) {
  const marked = useMemo(() => (marks?.length ? [rehypeMarks(marks)] : []), [marks]);
  // A short, bounded visual reveal adds no wait to receiving or storing the answer.
  // Large passages use larger groups so animation does not create thousands of nodes.
  const passage = useMemo(
    () =>
      animate && stagger
        ? {
            length: Math.max(1, text.length),
            window: Math.min(900, Math.max(180, text.length * 1.8)),
            group: Math.max(4, Math.ceil(text.length / 240)),
          }
        : null,
    [animate, stagger, text.length],
  );
  // A layout can arrange the already sanitised blocks. Links, marks and HTML
  // keep the same policy as the plain reading, with only one parse.
  const rendered = Markdown({
    children: text,
    remarkPlugins: [[remarkGfm, GFM], remarkCjkFriendly],
    rehypePlugins: marked,
    skipHtml: true,
    urlTransform: followable,
    components: marked.length ? marking : components,
  });
  return (
    <AnimateWords.Provider value={animate}>
      <PassageReveal.Provider value={passage}>
        <Picked.Provider value={onMark ?? null}>
          {Layout && !marked.length ? <Layout>{rendered}</Layout> : rendered}
        </Picked.Provider>
      </PassageReveal.Provider>
    </AnimateWords.Provider>
  );
}

/**
 * The same reading of the same markdown, as a plain tree for the clipboard: what may be
 * followed or fetched is decided as above, and an image leaves only its words.
 */
export function markdownTree(text: string): CopyNode[] {
  // Without components of its own the library gives elements of plain HTML names.
  const read = Markdown({
    children: text,
    remarkPlugins: [[remarkGfm, GFM], remarkCjkFriendly],
    skipHtml: true,
    urlTransform: followable,
  });
  const nodes = (from: ReactNode): CopyNode[] =>
    Children.toArray(from).flatMap((node): CopyNode[] => {
      // A lone line break only sets the source's blocks and lines apart.
      if (typeof node === 'string') return node === '\n' ? [] : [node];
      if (
        !isValidElement<{ children?: ReactNode; href?: string; start?: number; alt?: string }>(node)
      )
        return [];
      const { children, href, start, alt } = node.props;
      if (node.type === Fragment) return nodes(children);
      if (node.type === 'img') return alt ? [alt] : [];
      return [el(String(node.type), nodes(children), { href: href || undefined, start })];
    });
  return nodes(read);
}
