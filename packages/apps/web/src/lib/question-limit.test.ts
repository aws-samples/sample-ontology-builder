import { readFileSync } from 'node:fs';
import path from 'node:path';
import { expect, test } from 'vitest';
import { QUESTION_CHARACTERS, questionLength, withinQuestionLimit } from './question-limit';

const here = path.dirname(new URL(import.meta.url).pathname);

type Property = { maxLength?: number; anyOf?: { maxLength?: number }[] };
const schemas: Record<string, { properties: Record<string, Property> }> = JSON.parse(
  readFileSync(path.join(here, 'api/openapi.json'), 'utf-8'),
).components.schemas;
const maxLength = (schema: string, field: string) => {
  const property = schemas[schema].properties[field];
  return property.maxLength ?? property.anyOf?.find((type) => type.maxLength)?.maxLength;
};

test("the screen's question limit is the API's, for a question, a turn and own words", () => {
  // openapi.json is the API's own schema (scripts/api_types.py --check keeps it so).
  expect(QUESTION_CHARACTERS).toBe(10_000);
  for (const [schema, field] of [
    ['QuestionInput', 'question'],
    ['TurnInput', 'question'],
    ['ClarificationReply', 'text'],
    ['ReferenceInput', 'question'],
  ])
    expect(maxLength(schema, field), `${schema}.${field}`).toBe(QUESTION_CHARACTERS);
});

test('a question is counted as the API counts it: characters, its surrounding spaces stripped', () => {
  expect(questionLength('  매출  \n')).toBe(2);
  // One character outside the basic plane is two UTF-16 units but one character.
  expect(questionLength('😀')).toBe(1);
  expect(withinQuestionLimit('가'.repeat(QUESTION_CHARACTERS))).toBe(true);
  expect(withinQuestionLimit(` ${'가'.repeat(QUESTION_CHARACTERS)} `)).toBe(true);
  expect(withinQuestionLimit('가'.repeat(QUESTION_CHARACTERS + 1))).toBe(false);
  expect(withinQuestionLimit('😀'.repeat(QUESTION_CHARACTERS))).toBe(true);
});
