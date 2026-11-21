import { useMemo, type ReactNode } from 'react';
import type { Mark } from '../../lib/documents';
import { useTranslation } from 'react-i18next';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { DocumentLoading } from './DocumentLoading';

/** A piece of the segment's text: where it starts, and the words. */
export type Span = { start: number; text: string };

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
        role="button"
        tabIndex={0}
        onClick={() => onPick(lead.id)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            onPick(lead.id);
          }
        }}
      >
        {piece}
      </mark>,
    );
  }
  return pieces;
}

/**
 * A document with no page image, shown as it was written: markdown through the one
 * markdown renderer (headings, lists with their numbers, emphasis, tables), its evidence
 * marked on the rendered words by their place in the text; plain text line by line, as
 * it is.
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
  const spans = useMemo(
    () =>
      marks.map((m) => ({
        start: m.evidence.start,
        end: m.evidence.end,
        id: m.id,
        active: m.active,
      })),
    [marks],
  );
  if (!plain) {
    return (
      <section className="source-text" aria-label={t('sourceText.label')}>
        <ModelMarkdown text={text} marks={spans} onMark={onPick} fallback={<DocumentLoading />} />
      </section>
    );
  }
  return (
    <section className="source-text plain" aria-label={t('sourceText.label')}>
      <p>
        {lines(text).map((span, j) => (
          <span key={j}>
            {j > 0 && <br />}
            {marked(span, marks, onPick)}
          </span>
        ))}
      </p>
    </section>
  );
}

/** The text's lines, each where it starts. */
function lines(text: string): Span[] {
  const found: Span[] = [];
  let start = 0;
  for (const line of text.split('\n')) {
    found.push({ start, text: line });
    start += line.length + 1;
  }
  return found;
}
