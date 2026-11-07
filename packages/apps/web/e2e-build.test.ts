import { bundleOwnership } from './e2e-build';

const libraryChunks = [
  {
    fileName: 'assets/format-a.js',
    modules: {
      '/private/project/node_modules/.pnpm/sql-formatter@1/node_modules/sql-formatter/lib/index.js':
        {
          renderedLength: 10,
        },
    },
  },
  {
    fileName: 'assets/highlight-b.js',
    modules: {
      '/private/project/node_modules/highlight.js/lib/core.js': { renderedLength: 10 },
    },
  },
  {
    fileName: 'assets/markdown-c.js',
    modules: {
      '/private/project/node_modules/react-markdown/index.js': { renderedLength: 10 },
    },
  },
];

test('a heavy library in the entry is owned by the entry, regardless of its filename', () => {
  const result = bundleOwnership([
    {
      fileName: 'assets/main-a.js',
      modules: {
        '/private/project/src/pages/project/ProjectPage.tsx': { renderedLength: 20 },
        '/private/project/node_modules/react-markdown/index.js': { renderedLength: 10 },
      },
    },
    ...libraryChunks.slice(0, 2),
  ]);
  expect(result.chunks.projectPage).toEqual(['assets/main-a.js']);
  expect(result.chunks.markdown).toEqual(['assets/main-a.js']);
  expect(JSON.stringify(result)).not.toContain('/private/');
});

test('all contributing chunks are kept while a fully removed module owns no code', () => {
  const result = bundleOwnership([
    {
      fileName: 'assets/page-a.js',
      modules: {
        'C:\\private\\project\\src\\pages\\project\\ProjectPage.tsx': { renderedLength: 20 },
      },
    },
    {
      fileName: 'assets/shared-b.js',
      modules: {
        '/private/project/node_modules/highlight.js/lib/languages/sql.js?commonjs-proxy': {
          renderedLength: 10,
        },
        '/private/project/node_modules/react-markdown/index.js': { renderedLength: 0 },
      },
    },
    ...libraryChunks,
  ]);
  expect(result.chunks.highlighter).toEqual(['assets/highlight-b.js', 'assets/shared-b.js']);
  expect(result.chunks.markdown).toEqual(['assets/markdown-c.js']);
});

test('missing ownership cannot make a loading assertion pass vacuously', () => {
  expect(() => bundleOwnership(libraryChunks)).toThrow('missing: projectPage');
});

test('project code in an initial shared chunk is checked even when ProjectPage is separate', () => {
  const result = bundleOwnership([
    {
      fileName: 'assets/page-a.js',
      modules: {
        '/private/project/src/pages/project/ProjectPage.tsx': { renderedLength: 20 },
      },
    },
    {
      fileName: 'assets/initial-b.js',
      modules: {
        '/private/project/src/pages/project/QuestionProgress.tsx': { renderedLength: 10 },
      },
    },
    ...libraryChunks,
  ]);
  expect(result.chunks.projectPage).toEqual(['assets/page-a.js']);
  expect(result.chunks.projectArea).toEqual(['assets/initial-b.js', 'assets/page-a.js']);
});

test.each([undefined, NaN, Infinity, -1, '10'])(
  'unknown or invalid rendered length %s cannot hide another contributing chunk',
  (renderedLength) => {
    expect(() =>
      bundleOwnership([
        {
          fileName: 'assets/page-a.js',
          modules: {
            '/private/project/src/pages/project/ProjectPage.tsx': { renderedLength: 20 },
          },
        },
        ...libraryChunks,
        {
          fileName: 'assets/initial-b.js',
          modules: {
            '/private/project/node_modules/react-markdown/lib/index.js': { renderedLength },
          },
        },
      ]),
    ).toThrow('invalid renderedLength');
  },
);
