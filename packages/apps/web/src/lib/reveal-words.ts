/**
 * How a reply's words come in when it arrives: word by word, each in a short group that
 * comes together, a sentence always beginning a group of its own. Joined back, the words
 * and the spaces after them are the text as written.
 */

/** Words in a group that comes in together. */
const GROUP = 2;
/** Groups after this many come in with the last of them, so a long reply never trails. */
const MAX_GROUPS = 36;
/** One group after the other, and how long each takes to come in (answer-chat.css). */
export const REVEAL_STAGGER_MS = 35;
export const REVEAL_MS = 420;

/** A word, the space after it, where it begins in the text, and the group it comes in with. */
export type RevealWord = { word: string; space: string; start: number; group: number };

const SENTENCE_END = /[.?!…。？！]["'’”)\]]*$/u;

export function revealWords(text: string): RevealWord[] {
  const words: RevealWord[] = [];
  let group = 0;
  let inGroup = 0;
  const said = text.trim();
  const lead = text.indexOf(said);
  for (const { 1: word, 2: space, index } of said.matchAll(/(\S+)(\s*)/gu)) {
    if (inGroup === GROUP) {
      group += 1;
      inGroup = 0;
    }
    words.push({ word, space, start: lead + index, group: Math.min(group, MAX_GROUPS) });
    inGroup += 1;
    if (SENTENCE_END.test(word)) inGroup = GROUP;
  }
  return words;
}

/** When the last group of `text` has mostly come in: what follows the words waits that long. */
export function revealedAfterMs(text: string): number {
  const last = revealWords(text).at(-1)?.group ?? 0;
  return last * REVEAL_STAGGER_MS + Math.round(REVEAL_MS * 0.6);
}
