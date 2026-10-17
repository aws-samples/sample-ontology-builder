import { expect, test } from 'vitest';
import { documentLibrary } from './document-library';
import type { DocumentRecord } from './documents';
import type { DocumentCollection } from './document-collections';
import type { WebSource } from './web-sources';

const collection = { id: 'c', name: 'docs.example.com', documents: 2854 } as DocumentCollection;
const site = {
  id: 'w',
  start_url: 'https://docs.example.com/',
  collection_id: 'c',
} as WebSource;
const pages = Array.from({ length: 2854 }, (_, i) => ({
  id: `page-${i}`,
  name: `${i}.md`,
  source: { collection_id: 'c' },
})) as DocumentRecord[];

test('a website, its collection, and all its pages are one library document', () => {
  const result = documentLibrary(pages, [collection], [site]);
  expect(result).toEqual([{ kind: 'web', id: 'w', name: collection.name, web: site, collection }]);
});

test('individual uploads and folders remain independent, including identical names', () => {
  const file = { id: 'd', name: collection.name } as DocumentRecord;
  const folder = { ...collection, id: 'f' };
  const result = documentLibrary(
    [
      ...pages,
      file,
      { ...pages[0], id: 'folder-page', source: { ...pages[0].source!, collection_id: 'f' } },
    ],
    [collection, folder],
    [site],
  );
  expect(result.map(({ kind, id }) => [kind, id])).toEqual([
    ['web', 'w'],
    ['folder', 'f'],
    ['file', 'd'],
  ]);
});

test('sites before import count once, and an unavailable parent does not hide an orphan', () => {
  const pending = { ...site, collection_id: '' };
  expect(documentLibrary([], [], [pending])).toHaveLength(1);
  expect(documentLibrary([pages[0]], [], [])).toEqual([
    { kind: 'file', id: pages[0].id, name: pages[0].name, document: pages[0] },
  ]);
});
