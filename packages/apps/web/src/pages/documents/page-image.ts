import { useQuery } from '@tanstack/react-query';
import { documentsApi, type Box } from '../../lib/documents';
import { keys } from '../../lib/query-keys';

/** A region of a page (fractions of its size) as CSS placing it over the page. */
export const place = (box: Box) => ({
  left: `${box.left * 100}%`,
  top: `${box.top * 100}%`,
  width: `${box.width * 100}%`,
  height: `${box.height * 100}%`,
});

/** A page's image (its signed URL), shared by the page, its thumbnail and its figures. */
export const pageQuery = (
  projectId: string,
  documentId: string,
  index: number,
  version?: number,
) => ({
  queryKey: [...keys.documentPart(projectId, documentId, 'page', index), version ?? 'legacy'],
  queryFn: () => documentsApi.page(projectId, documentId, index, version),
  staleTime: 50 * 60 * 1000, // the URL is signed for an hour
});

export function usePageImage(
  projectId: string,
  documentId: string,
  index: number,
  version?: number,
  enabled = true,
) {
  return useQuery({ ...pageQuery(projectId, documentId, index, version), enabled });
}
