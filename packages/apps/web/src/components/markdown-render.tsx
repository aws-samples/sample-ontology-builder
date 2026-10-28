import {
  Children,
  cloneElement,
  createContext,
  isValidElement,
  useContext,
  type CSSProperties,
  type ReactNode,
} from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkCjkFriendly from 'remark-cjk-friendly';
import remarkGfm from 'remark-gfm';
import './ui.css';
import './streaming-text.css';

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
const graphemes = new Intl.Segmenter(undefined, { granularity: 'grapheme' });

/** Stable keyed spans reveal only newly appended words. Formatting and links remain intact. */
function Prose({ children }: { children: ReactNode }) {
  const animate = useContext(AnimateWords);
  if (!animate) return children;
  let count = 0;
  const words = (nodes: ReactNode, path = ''): ReactNode =>
    Children.map(nodes, (child, index) => {
      const key = `${path}:${index}`;
      if (typeof child === 'string') {
        // Small stable grapheme groups preserve emoji and natural inline wrapping.
        const chars = [...graphemes.segment(child)].map((part) => part.segment);
        const groups: ReactNode[] = [];
        for (let start = 0; start < chars.length; start += 4) {
          const text = chars.slice(start, start + 4).join('');
          groups.push(
            <span
              key={`${key}:${start}`}
              className="model-word"
              style={{ '--word-group': Math.min(8, count++) } as CSSProperties}
            >
              {text}
            </span>,
          );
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

const components: Components = {
  p: ({ children }) => (
    <p>
      <Prose>{children}</Prose>
    </p>
  ),
  li: ({ children, className }) => (
    <li className={className}>
      <Prose>{children}</Prose>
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
}: {
  text: string;
  animate?: boolean;
}) {
  return (
    <AnimateWords.Provider value={animate}>
      <Markdown
        remarkPlugins={[remarkGfm, remarkCjkFriendly]}
        skipHtml
        urlTransform={followable}
        components={components}
      >
        {text}
      </Markdown>
    </AnimateWords.Provider>
  );
}
