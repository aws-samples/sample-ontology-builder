import { Fragment, type CSSProperties } from 'react';
import { revealWords } from '../../lib/reveal-words';

/**
 * A reply's words: as written, or, when the reply has just arrived, each short group
 * coming in after the one before (answer-chat.css). Every word is in the page at once, so
 * a screen reader reads it whole; only how it is drawn is staggered, and with reduced
 * motion not at all.
 */
export function RevealWords({ text, live }: { text: string; live: boolean }) {
  if (!live) return text;
  return (
    <span className="reveal-words">
      {revealWords(text).map(({ word, space, group }, i) => (
        <Fragment key={i}>
          <span className="reveal-word" style={{ '--group': group } as CSSProperties}>
            {word}
          </span>
          {space}
        </Fragment>
      ))}
    </span>
  );
}
