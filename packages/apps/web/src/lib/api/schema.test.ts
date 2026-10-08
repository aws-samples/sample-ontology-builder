import { readFileSync } from 'node:fs';
import path from 'node:path';
import openapiTS, { astToString } from 'openapi-typescript';

const here = path.dirname(new URL(import.meta.url).pathname);

test('the API types are made from the schema beside them (mise run api-types)', async () => {
  const schema = JSON.parse(readFileSync(path.join(here, 'openapi.json'), 'utf-8'));
  const made = astToString(await openapiTS(schema));
  const committed = readFileSync(path.join(here, 'schema.gen.ts'), 'utf-8');
  // The committed file carries the generator's header; the types themselves must match.
  expect(committed.endsWith(made)).toBe(true);
});
