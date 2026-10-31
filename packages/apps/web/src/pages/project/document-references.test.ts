import { expect, test } from 'vitest';
import type { DocumentPassage, PublishedAnswerSection } from '../../lib/agentChat';
import { documentReferences, sectionDocuments } from './document-references';

const passage = (id: string, segment: number): DocumentPassage => ({
  document_id: id,
  document_name: 'Shared document name',
  collection_id: '',
  path: '',
  section: '',
  page: null,
  segment,
  last_modified: '',
  text: `Saved excerpt ${segment}`,
  source_url: '',
  uri: '',
  via: 'get_document_evidence',
});
const section = (references: PublishedAnswerSection['references']): PublishedAnswerSection => ({
  id: 'section',
  index: 0,
  text: 'A saved paragraph.',
  kinds: ['source'],
  references,
});

test('document numbering follows the existing footer order and groups only matching IDs', () => {
  const passages = [passage('b', 1), passage('a', 2), passage('b', 3)];
  const before = structuredClone(passages);
  const documents = documentReferences(passages, 'Untitled');
  expect(documents.map(({ id, number, quotes }) => [id, number, quotes.length])).toEqual([
    ['b', 1, 2],
    ['a', 2, 1],
  ]);
  expect(passages).toEqual(before);
});

test('explicit source IDs share footer numbers and repeated references appear once', () => {
  const documents = documentReferences([passage('b', 1), passage('a', 2)], 'Untitled');
  const saved = section([
    { id: 'a', kind: 'source' },
    { id: 'graph-1', kind: 'source', document_id: 'b' },
    { id: 'graph-2', kind: 'source', documents: ['a'], sources: [{ document_id: 'b' }] },
  ]);
  expect(sectionDocuments(saved, documents).map(({ number }) => number)).toEqual([1, 2]);
});

test('unknown, unavailable and misleading IDs never become inferred document citations', () => {
  const documents = documentReferences([passage('b', 1)], 'Untitled');
  const saved = section([
    { id: 'Shared document name', kind: 'source' },
    { id: 'a', kind: 'source' },
    { id: 'b', kind: 'source', document_id: 'unavailable' },
    { id: 'b', kind: 'calculation' },
  ]);
  expect(sectionDocuments(saved, documents)).toEqual([]);
  expect(sectionDocuments(section([{ id: 'b', kind: 'source' }]), [])).toEqual([]);
});

test.each([['project'], ['calculation'], ['source', 'calculation']] as const)(
  'non-document sections keep their original presentation: %j',
  (...kinds) => {
    const documents = documentReferences([passage('b', 1)], 'Untitled');
    const saved = section([{ id: 'b', kind: 'source' }]);
    expect(sectionDocuments({ ...saved, kinds: [...kinds] }, documents)).toEqual([]);
  },
);
