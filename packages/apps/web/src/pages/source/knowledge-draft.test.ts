import type { Change } from '../../lib/knowledge';
import {
  baseShown,
  beginOn,
  emptyDraft,
  isQueued,
  movedOn,
  parseSavedDraft,
  withChange,
  withoutChange,
} from './knowledge-draft';

const one: Change = { kind: 'term.remove', term: 'a' };
const two: Change = { kind: 'term.remove', term: 'b' };

test('a kept draft is read back with its version; a bare list has none known', () => {
  expect(parseSavedDraft(JSON.stringify({ base: 3, changes: [one] }))).toEqual({
    base: 3,
    changes: [one],
  });
  expect(parseSavedDraft(JSON.stringify({ changes: [one] }))).toEqual({
    base: null,
    changes: [one],
  });
  expect(parseSavedDraft(JSON.stringify([one]))).toEqual({ base: -1, changes: [one] });
});

test('nothing kept, or nothing readable, is no draft', () => {
  expect(parseSavedDraft(null)).toEqual(emptyDraft());
  expect(parseSavedDraft('{not json')).toEqual(emptyDraft());
  expect(parseSavedDraft(JSON.stringify({ base: 1 }))).toEqual(emptyDraft());
});

test('the version is recorded once; the last change taken out leaves no draft', () => {
  const begun = beginOn(withChange(emptyDraft(), one), 4);
  expect(begun).toEqual({ base: 4, changes: [one] });
  expect(beginOn(begun, 5)).toBe(begun);
  const both = withChange(begun, two);
  expect(withoutChange(both, 0)).toEqual({ base: 4, changes: [two] });
  expect(withoutChange(withoutChange(both, 0), 0)).toEqual(emptyDraft());
});

test('a draft begun on another version has moved; an unknown version is a question mark', () => {
  expect(movedOn(null, 4)).toBe(false);
  expect(movedOn(undefined, 4)).toBe(false);
  expect(movedOn(4, 4)).toBe(false);
  expect(movedOn(3, 4)).toBe(true);
  expect(baseShown(3)).toBe('v3');
  expect(baseShown(-1)).toBe('?');
});

test('a change is queued when the very same change is in the draft', () => {
  expect(isQueued([one], { kind: 'term.remove', term: 'a' })).toBe(true);
  expect(isQueued([one], two)).toBe(false);
});
