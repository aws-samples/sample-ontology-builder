import {
  Children,
  cloneElement,
  createContext,
  isValidElement,
  useContext,
  useMemo,
  type CSSProperties,
  type ReactNode,
} from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkCjkFriendly from 'remark-cjk-friendly';
import remarkGfm from 'remark-gfm';
import './ui.css';
import './streaming-text.css';

// A range written with one tilde ("1월~7월", "314~377건") is a range, not struck-through
// text: only a double tilde (~~like this~~) strikes through (2026-11-18, two ranges in one
// line struck out the words between them).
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

const components: Components = {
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
export default function MarkdownRender({
  text,
  animate = false,
  stagger = false,
}: {
  text: string;
  animate?: boolean;
  stagger?: boolean;
}) {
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
  return (
    <AnimateWords.Provider value={animate}>
      <PassageReveal.Provider value={passage}>
        <Markdown
          remarkPlugins={[[remarkGfm, GFM], remarkCjkFriendly]}
          skipHtml
          urlTransform={followable}
          components={components}
        >
          {text}
        </Markdown>
      </PassageReveal.Provider>
    </AnimateWords.Provider>
  );
}
