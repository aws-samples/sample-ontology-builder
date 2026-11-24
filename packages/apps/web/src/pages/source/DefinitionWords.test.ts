import { expect, test } from 'vitest';
import type { DefinitionStructure, DraftWord } from '../../lib/knowledge';
import {
  firstChoices,
  newItems,
  relationUseKey,
  termsWithChoices,
  valueTyped,
  withChoices,
} from './DefinitionWords';

const near = (target: string, value: number | null) => ({
  relation: '근처',
  target_kind: 'individual' as const,
  target,
  value,
});
const blank = { table: null, conditions: [], related_rows: [], unmapped: [] };
const words: DraftWord[] = [
  { word: '근처', kind: 'relation', unit: 'm', vague: { asks: '근처는 몇 m?', unit: 'm' } },
  { word: '봄날카페', kind: 'individual' },
  { word: '지하철역', kind: 'individual' },
];

test('one relation used in two definitions holds its own value in each', () => {
  const outer: DefinitionStructure = { ...blank, relations: [near('봄날카페', null)] };
  const inner: DefinitionStructure = { ...blank, relations: [near('지하철역', 500)] };
  const choices = firstChoices(words);
  // The person answers the outer's unstated value; the inner's stated one is its own.
  const values = { [relationUseKey('', outer.relations![0]!)]: 300 };
  expect(withChoices(outer, words, choices, values).relations![0]!.value).toBe(300);
  const [station] = termsWithChoices(
    [
      {
        term: '역세권',
        meaning: '',
        synonyms: [],
        refers: [],
        structure: inner,
        source: '',
        added_by: '',
        added_at: '',
      },
    ],
    words,
    choices,
    values,
  );
  expect(station!.structure!.relations![0]!.value).toBe(500);
  // A new relation's default: the first value given among its uses.
  const [relation] = newItems(words, choices, [withChoices(outer, words, choices, values), inner]);
  expect(relation).toMatchObject({
    kind: 'relation_type.add',
    relation: { name: '근처', parameter: { unit: 'm', default: 300 } },
  });
});

test('U13: a value typed is never below zero; emptied or no number, none', () => {
  expect(valueTyped('300')).toBe(300);
  expect(valueTyped('-5')).toBe(0);
  expect(valueTyped('')).toBeNull();
  expect(valueTyped('abc')).toBeNull();
});
