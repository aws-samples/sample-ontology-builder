import type { DocumentCollection } from './document-collections';
import type { DocumentRecord } from './documents';
import type { WebSource } from './web-sources';

export type LibraryEntry =
  | { kind: 'file'; id: string; name: string; document: DocumentRecord }
  | { kind: 'folder'; id: string; name: string; collection: DocumentCollection }
  | {
      kind: 'web';
      id: string;
      name: string;
      web: WebSource;
      collection?: DocumentCollection;
    };

/** A site owns its collection; a collection owns its pages/files. Count each root once. */
export function documentLibrary(
  documents: DocumentRecord[],
  collections: DocumentCollection[],
  sites: WebSource[],
): LibraryEntry[] {
  const parents = new Set(collections.map((c) => c.id));
  const webCollections = new Set(sites.map((s) => s.collection_id).filter(Boolean));
  const entries: LibraryEntry[] = sites.map((web) => {
    const collection = collections.find((c) => c.id === web.collection_id);
    return {
      kind: 'web',
      id: web.id,
      name: collection?.name || web.start_url,
      web,
      collection,
    };
  });
  for (const collection of collections) {
    if (!webCollections.has(collection.id))
      entries.push({ kind: 'folder', id: collection.id, name: collection.name, collection });
  }
  for (const document of documents) {
    const parent = document.source?.collection_id;
    // Retain orphaned documents if their parent is unavailable.
    if (parent && (parents.has(parent) || webCollections.has(parent))) continue;
    entries.push({ kind: 'file', id: document.id, name: document.name, document });
  }
  return entries;
}
