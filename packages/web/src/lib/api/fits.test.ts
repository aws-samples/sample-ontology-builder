import path from 'node:path';
import ts from 'typescript';

// The check is a type: each case is compiled against fits.ts, and its verdict is whether
// `fieldsOf<Screen, Api>(true)` compiles.
const here = path.dirname(new URL(import.meta.url).pathname);

const cases: Record<string, { api: string; screen: string; fits: boolean }> = {
  'the same fields': { api: '{ n: number; s: string }', screen: '{ n: number }', fits: true },
  'a field renamed': { api: '{ m: number }', screen: '{ n: number }', fits: false },
  'a field retyped': { api: '{ n: string }', screen: '{ n: number }', fits: false },
  'a literal set the API no longer sends': {
    api: "{ status: 'done' | 'failed' }",
    screen: "{ status: 'running' | 'finished' }",
    fits: false,
  },
  'a field retyped in a list of objects': {
    api: '{ rows: { id: string }[] }',
    screen: '{ rows: { id: number }[] }',
    fits: false,
  },
  'a list become one value': { api: '{ ids: string }', screen: '{ ids: string[] }', fits: false },
  'a field made nullable': { api: '{ n: number | null }', screen: '{ n: number }', fits: false },
  'a field made optional with a null default': {
    api: '{ n?: number | null }',
    screen: '{ n: number }',
    fits: false,
  },
  'an optional field that cannot be null': {
    api: '{ n?: number }',
    screen: '{ n: number }',
    fits: false,
  },
  'a nested field made nullable': {
    api: '{ box: { left: number | null } }',
    screen: '{ box: { left: number } }',
    fits: false,
  },
  'a null default read as null': {
    api: '{ n?: number | null }',
    screen: '{ n: number | null }',
    fits: true,
  },
  'a status narrowed': {
    api: '{ status: string }',
    screen: "{ status: 'running' | 'done' }",
    fits: true,
  },
  'an operator widened': { api: "{ op: '=' | 'in' }", screen: '{ op: string }', fits: true },
  'a null taken that never comes': {
    api: '{ n: number }',
    screen: '{ n: number | null }',
    fits: true,
  },
  'a nested object with fields left out': {
    api: '{ box: { left: number; top: number } | null }',
    screen: '{ box: { left: number } | null }',
    fits: true,
  },
  'a type holding itself': {
    api: 'A; type A = { id: string; proposed: A | null }',
    screen: 'B; type B = { id: string; proposed: B | null }',
    fits: true,
  },
  'a type holding itself, retyped': {
    api: 'A; type A = { id: string; proposed: A | null }',
    screen: 'B; type B = { id: number; proposed: B | null }',
    fits: false,
  },
};

function verdicts(): Record<string, string[]> {
  const files = new Map(
    Object.entries(cases).map(([name, c], i) => [
      path.join(here, `__fits_case_${i}.ts`),
      {
        name,
        text:
          "import { fieldsOf } from './fits';\n" +
          `type Api = ${c.api};\ntype Screen = ${c.screen};\n` +
          'export const checked = fieldsOf<Screen, Api>(true);\n',
      },
    ]),
  );
  const options: ts.CompilerOptions = {
    strict: true,
    noEmit: true,
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.ESNext,
    moduleResolution: ts.ModuleResolutionKind.Bundler,
    lib: ['lib.es2022.d.ts'],
    types: [],
    skipLibCheck: true,
  };
  const host = ts.createCompilerHost(options);
  const { fileExists, readFile, getSourceFile } = host;
  host.fileExists = (name) => files.has(name) || fileExists(name);
  host.readFile = (name) => files.get(name)?.text ?? readFile(name);
  host.getSourceFile = (name, version, ...rest) => {
    const fixture = files.get(name);
    return fixture
      ? ts.createSourceFile(name, fixture.text, version)
      : getSourceFile(name, version, ...rest);
  };
  const program = ts.createProgram([...files.keys()], options, host);
  const out: Record<string, string[]> = {};
  for (const [file, { name }] of files) {
    out[name] = ts
      .getPreEmitDiagnostics(program, program.getSourceFile(file))
      .map((d) => ts.flattenDiagnosticMessageText(d.messageText, '\n'));
  }
  return out;
}

test('a screen type fits the API type by each field’s name, type, null and presence', () => {
  const found = verdicts();
  const wrong = Object.entries(cases)
    .filter(([name, c]) => (found[name].length === 0) !== c.fits)
    .map(([name, c]) => `${name}: expected ${c.fits ? 'fits' : 'a misfit'}, ${found[name]}`);
  expect(wrong).toEqual([]);
  // A misfit names its field's path and why.
  expect(found['a field retyped in a list of objects'].join()).toContain(
    'rows[].id: the API sends another type',
  );
  expect(found['a field made nullable'].join()).toContain('n: the API may send null');
}, 60_000);
