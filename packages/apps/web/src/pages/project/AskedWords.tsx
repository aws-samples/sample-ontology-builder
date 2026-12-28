import type { CSSProperties } from 'react';
import { askedParts } from '../../lib/asked-points';
import { revealWords } from '../../lib/reveal-words';
import { Revealed, RevealWords } from './RevealWords';
import { WholeDates } from './WholeDates';
import './asked-words.css';

/**
 * The words of a question back, as written. Its numbered points are set as a list: a point's
 * second line stands under its first word, not under its number, and the points stand apart.
 * The numbers are the text's own, since a reply names its points by them.
 */
export function AskedWords({ text, live = false }: { text: string; live?: boolean }) {
  const parts = askedParts(text);
  if (!parts.some((part) => part.kind === 'points'))
    return (
      <div className="asked-words">
        <RevealWords text={text} live={live} />
      </div>
    );
  // Every word in the group it has in the whole, so the points come in as one reply does.
  const words = live ? revealWords(text) : [];
  /** A stretch of the text; the breaks that end it are its block's own, and take no room. */
  const stretch = (start: number, end: number) => {
    const said = text.slice(start, end);
    const lead = said.slice(0, said.length - said.trimStart().length);
    const body = said.trim();
    // A number with no space after it (１．店舗) is one word with what it numbers.
    const here = words.flatMap((word) => {
      const from = Math.max(word.start, start);
      const to = Math.min(word.start + word.word.length, end);
      return from < to ? [{ ...word, word: text.slice(from, to) }] : [];
    });
    return (
      <>
        {lead}
        {live ? (
          <Revealed
            words={here.map((word, i) => (i < here.length - 1 ? word : { ...word, space: '' }))}
          />
        ) : (
          <WholeDates text={body} />
        )}
        <span className="asked-end">{said.slice(lead.length + body.length)}</span>
      </>
    );
  };
  return (
    <div className={live ? 'asked-words reveal-words' : 'asked-words'}>
      {parts.map((part) =>
        part.kind === 'line' ? (
          <p key={part.start}>{stretch(part.start, part.end)}</p>
        ) : (
          <ol
            key={part.start}
            role="list"
            className="asked-points"
            style={
              {
                '--asked-number': `${Math.max(
                  ...part.points.map((point) => room(text.slice(point.start, point.words))),
                )}em`,
              } as CSSProperties
            }
          >
            {part.points.map((point) => {
              const number = text.slice(point.start, point.words).trimStart();
              const from = point.words - number.length;
              const group = words.findLast((word) => word.start <= from)?.group;
              return (
                <li key={point.start}>
                  {text.slice(point.start, from)}
                  <span
                    className={live ? 'asked-number reveal-word' : 'asked-number'}
                    style={live ? ({ '--group': group } as CSSProperties) : undefined}
                  >
                    {number}
                  </span>
                  {stretch(point.words, point.end)}
                </li>
              );
            })}
          </ol>
        ),
      )}
    </div>
  );
}

/** How wide a number is with the space after it, in em: a full-width letter is a whole one. */
const room = (number: string) =>
  [...number.trim()].reduce((wide, letter) => wide + (/[^ -~]/u.test(letter) ? 1 : 0.55), 0.4);
