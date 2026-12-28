import { expect, it } from 'vitest';
import en from './locales/en/knowledge';
import ja from './locales/ja/knowledge';
import ko from './locales/ko/knowledge';

// The empty definitions page teaches by example: a condition, a period, and a concept made of
// another. The form's own hints speak of the same concept, so the two read as one lesson.
it.each([
  ['ko', ko.define, '휴면 고객'],
  ['en', en.define, 'dormant customer'],
  ['ja', ja.define, '休眠顧客'],
])('the %s examples of a definition build on each other', (_, define, concept) => {
  for (const example of [
    define.example2,
    define.example3,
    define.placeholder,
    define.namePlaceholder,
  ])
    expect(example.toLowerCase()).toContain(concept);
});
