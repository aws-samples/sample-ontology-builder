import type { ReactNode } from 'react';
import type { Mark } from './DocumentViewer';
import { useTranslation } from 'react-i18next';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { DocumentLoading } from './DocumentLoading';

/** A piece of the segment's text: where it starts, and the words. */
export type Span = { start: number; text: string };

type Block =
  | { kind: 'heading'; level: number; span: Span }
  | { kind: 'item'; ordered: boolean; span: Span }
  | { kind: 'quote'; span: Span }
  | { kind: 'table'; rows: Span[][] }
  | { kind: 'paragraph'; lines: Span[] };

const cells = (line: Span): Span[] => {
  const found: Span[] = [];
  let at = line.text.indexOf('|');
  while (at >= 0) {
    const next = line.text.indexOf('|', at + 1);
    if (next < 0) break;
    const raw = line.text.slice(at + 1, next);
    const lead = raw.length - raw.trimStart().length;
    found.push({ start: line.start + at + 1 + lead, text: raw.trim() });
    at = next;
  }
  return found;
};

/**
 * Markdown read into blocks, each keeping where its words sit in the text, so the
 * evidence (character spans of the text) marks the rendered words exactly.
 */
export function blocks(text: string, plain: boolean): Block[] {
  const lines: Span[] = [];
  let start = 0;
  for (const line of text.split('\n')) {
    lines.push({ start, text: line });
    start += line.length + 1;
  }
  if (plain) return [{ kind: 'paragraph', lines }];
  const found: Block[] = [];
  let paragraph: Span[] = [];
  let table: Span[][] = [];
  const flush = () => {
    if (paragraph.length) found.push({ kind: 'paragraph', lines: paragraph });
    if (table.length) found.push({ kind: 'table', rows: table });
    paragraph = [];
    table = [];
  };
  for (const line of lines) {
    const t = line.text;
    const skip = (n: number) => ({ start: line.start + n, text: t.slice(n) });
    const heading = /^(#{1,6})\s+/.exec(t);
    const item = /^\s*([-*+]|\d+[.)])\s+/.exec(t);
    if (!t.trim()) flush();
    else if (/^\s*\|/.test(t)) {
      if (paragraph.length) flush();
      // The |---|---| line under a header only draws the table.
      if (!/^\s*\|?[\s:|-]+\|?\s*$/.test(t)) table.push(cells(line));
    } else if (heading) {
      flush();
      found.push({ kind: 'heading', level: heading[1].length, span: skip(heading[0].length) });
    } else if (item) {
      flush();
      found.push({ kind: 'item', ordered: /\d/.test(item[1]), span: skip(item[0].length) });
    } else if (t.startsWith('>')) {
      flush();
      found.push({ kind: 'quote', span: skip(t.match(/^>\s?/)![0].length) });
    } else {
      if (table.length) flush();
      paragraph.push(line);
    }
  }
  flush();
  return found;
}

/**
 * The span's words with the marks that fall in it. Marks may overlap: the words are cut
 * at every boundary, and each piece takes the marks that cover it (the active one wins).
 */
export function marked(span: Span, marks: Mark[], onPick: (id: string) => void): ReactNode[] {
  const end = span.start + span.text.length;
  const inside = marks.filter((m) => m.evidence.start < end && m.evidence.end > span.start);
  const cuts = new Set([span.start, end]);
  for (const m of inside) {
    cuts.add(Math.max(span.start, m.evidence.start));
    cuts.add(Math.min(end, m.evidence.end));
  }
  const points = [...cuts].sort((a, b) => a - b);
  const pieces: ReactNode[] = [];
  for (let i = 0; i < points.length - 1; i++) {
    const [from, to] = [points[i], points[i + 1]];
    const piece = span.text.slice(from - span.start, to - span.start);
    const covering = inside.filter((m) => m.evidence.start <= from && m.evidence.end >= to);
    if (!covering.length) {
      pieces.push(piece);
      continue;
    }
    const lead = covering.find((m) => m.active) ?? covering[0];
    pieces.push(
      <mark
        key={from}
        data-active={lead.active}
        data-first={lead.active && from === lead.evidence.start ? true : undefined}
        onClick={() => onPick(lead.id)}
      >
        {piece}
      </mark>,
    );
  }
  return pieces;
}

/**
 * A document with no page image, shown as it was written: markdown as headings, lists
 * and tables; plain text as it is. The evidence is marked on it like on a page.
 */
export function SourceText({
  text,
  plain,
  marks,
  onPick,
}: {
  text: string;
  plain: boolean;
  marks: Mark[];
  onPick: (id: string) => void;
}) {
  const { t } = useTranslation('documents');
  // A source opened without annotations can use the full Markdown renderer. The
  // annotated view below keeps original character offsets for picking evidence.
  if (!plain && marks.length === 0) {
    return (
      <div className="source-text" aria-label={t('sourceText.label')}>
        <ModelMarkdown text={text} fallback={<DocumentLoading />} />
      </div>
    );
  }
  const words = (span: Span) => marked(span, marks, onPick);
  return (
    <div className={`source-text${plain ? ' plain' : ''}`} aria-label={t('sourceText.label')}>
      {blocks(text, plain).map((block, i) => {
        if (block.kind === 'heading') {
          const Tag = `h${Math.min(block.level + 2, 6)}` as 'h3';
          return <Tag key={i}>{words(block.span)}</Tag>;
        }
        if (block.kind === 'item') {
          return (
            <p key={i} className="source-item" data-ordered={block.ordered || undefined}>
              {words(block.span)}
            </p>
          );
        }
        if (block.kind === 'quote') return <blockquote key={i}>{words(block.span)}</blockquote>;
        if (block.kind === 'table') {
          const [head, ...body] = block.rows;
          return (
            <table key={i}>
              <thead>
                <tr>
                  {head.map((cell, j) => (
                    <th key={j}>{words(cell)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {body.map((row, r) => (
                  <tr key={r}>
                    {row.map((cell, j) => (
                      <td key={j}>{words(cell)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          );
        }
        return (
          <p key={i}>
            {block.lines.map((line, j) => (
              <span key={j}>
                {j > 0 && <br />}
                {words(line)}
              </span>
            ))}
          </p>
        );
      })}
    </div>
  );
}
