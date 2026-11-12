/**
 * Whether prose already says a sentence: the sentence, or its normalized text, is contained
 * in it. Normalized means the same characters (NFKC), without Markdown emphasis or code
 * marks, with runs of whitespace as one space and the sentence's closing stop optional.
 * Anything else, a paraphrase included, is not a repeat.
 */
export function proseRepeats(prose: string | null | undefined, sentence: string): boolean {
  const said = normalize(sentence).replace(/[.。．!?！？]+$/u, '');
  if (!said || !prose) return false;
  return prose.includes(sentence.trim()) || normalize(prose).includes(said);
}

function normalize(text: string): string {
  return text
    .normalize('NFKC')
    .replace(/[*_`~]+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}
