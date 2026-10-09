import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { ReviewDraft } from './ReviewDraft';

/** The graph uses the same selection, validation and apply form as the review workspace. */
export function DraftBar(props: { projectId: string; snapshot: KnowledgeSnapshot }) {
  return <ReviewDraft {...props} presentation="dialog" />;
}
