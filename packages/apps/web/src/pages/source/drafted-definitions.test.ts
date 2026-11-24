import { expect, test } from 'vitest';
import type { Change, TermKnowledge } from '../../lib/knowledge';
import { draftedDefinitions, forInference, sameName, termNamed } from './drafted-definitions';

const term = (name: string, meaning = '', synonyms: string[] = []): TermKnowledge => ({
  term: name,
  meaning,
  synonyms,
  refers: [],
  source: '',
  added_by: '',
  added_at: '',
  structure: { table: null, conditions: [], related_rows: [], unmapped: [], broader: ['위'] },
});

test('a name is one name whatever its case and spaces around it', () => {
  expect(sameName('VIP', ' vip ')).toBe(true);
  expect(sameName('VIP', 'VIP 고객')).toBe(false);
});

test('a word names a term by its name first, else by one of its other words', () => {
  const terms = [term('우수 고객', '', ['VIP']), term('vip')];
  expect(termNamed(terms, 'VIP')?.term).toBe('vip');
  expect(termNamed([terms[0]], 'vip')?.term).toBe('우수 고객');
  expect(termNamed(terms, '골드')).toBeUndefined();
});

test("the draft's definitions: each name once, its latest, in the latest's place", () => {
  const changes: Change[] = [
    { kind: 'term.add', term: term('VIP', 'first') },
    { kind: 'term.add', term: term('골드') },
    { kind: 'individual.add', individual: { name: '역', synonyms: [] } },
    { kind: 'term.add', term: term('vip', 'second') },
  ];
  const drafted = draftedDefinitions(changes);
  expect(drafted.terms.map((x) => [x.term, x.meaning])).toEqual([
    ['골드', ''],
    ['vip', 'second'],
  ]);
  expect(drafted.items).toEqual([{ kind: 'individual', id: '역', label: '역' }]);
});

test('definitions are read without the kinds confirmed into the draft, wherever read', () => {
  expect(forInference([term('VIP')])[0].structure?.broader).toEqual([]);
});
