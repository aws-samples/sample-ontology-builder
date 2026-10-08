import { REVEAL_MS, REVEAL_STAGGER_MS, revealedAfterMs, revealWords } from './reveal-words';

test('words come in two at a time, a sentence always beginning its own group', () => {
  const words = revealWords('안녕하세요! 이 프로젝트의 데이터에 대해 답해 드립니다.  다음은?');
  expect(words.map((w) => [w.word, w.group])).toEqual([
    ['안녕하세요!', 0],
    ['이', 1],
    ['프로젝트의', 1],
    ['데이터에', 2],
    ['대해', 2],
    ['답해', 3],
    ['드립니다.', 3],
    ['다음은?', 4],
  ]);
  // Joined back, the words and their spaces are the text as written.
  expect(words.map((w) => w.word + w.space).join('')).toBe(
    '안녕하세요! 이 프로젝트의 데이터에 대해 답해 드립니다.  다음은?',
  );
});

test('a long reply never trails: its last groups come in together', () => {
  const words = revealWords(Array.from({ length: 200 }, (_, i) => `w${i}`).join(' '));
  expect(words.at(-1)!.group).toBe(36);
  expect(revealedAfterMs(words.map((w) => w.word).join(' '))).toBe(
    36 * REVEAL_STAGGER_MS + Math.round(REVEAL_MS * 0.6),
  );
});

test('no words, nothing to wait for but the first', () => {
  expect(revealWords('   ')).toEqual([]);
  expect(revealedAfterMs('')).toBe(Math.round(REVEAL_MS * 0.6));
});
