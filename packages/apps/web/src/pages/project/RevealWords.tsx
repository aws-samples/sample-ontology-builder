import { Fragment, type CSSProperties } from 'react';
import { revealWords, type RevealWord } from '../../lib/reveal-words';
import { WholeDates } from './WholeDates';

/**
 * A reply's words: as written, or, when the reply has just arrived, each short group
 * coming in after the one before (answer-chat.css). Every word is in the page at once, so
 * a screen reader reads it whole; only how it is drawn is staggered, and with reduced
 * motion not at all.
 */
export function RevealWords({ text, live }: { text: string; live: boolean }) {
  if (!live) return <WholeDates text={text} />;
  return (
    <span className="reveal-words">
      <Revealed words={revealWords(text)} />
    </span>
  );
}

/** Words coming in, each in the group it has in the whole reply. */
export function Revealed({ words }: { words: RevealWord[] }) {
  return words.map(({ word, space, group }, i) => (
    <Fragment key={i}>
      <span className="reveal-word" style={{ '--group': group } as CSSProperties}>
        <WholeDates text={word} />
      </span>
      {space}
    </Fragment>
  ));
}
