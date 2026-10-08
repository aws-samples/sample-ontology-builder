import { useMemo } from 'react';
import type { DocumentSource } from '../../lib/concept-graph';
import { currentDocuments, useDocuments } from './DocumentsView';

/** Each analysed document by the concepts it speaks of, for the knowledge graph. */
export function useDocumentSources(projectId: string, enabled: boolean): DocumentSource[] {
  const { data } = useDocuments(projectId, enabled);
  // Stable while the list is: the graph lays itself out again only when documents change.
  return useMemo(
    () =>
      currentDocuments(data ?? [])
        .filter((d) => d.status === 'analyzed')
        .map((d) => ({
          id: d.id,
          name: d.name,
          summary: d.summary ?? '',
          concepts: Object.keys(d.concepts ?? {}),
        })),
    [data],
  );
}
