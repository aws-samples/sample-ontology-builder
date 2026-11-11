import type { AgentTurn, DocumentPassage, PublishedAnswerSection } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';

/** The same visibility boundary for the conversation and its evidence explorer. */
export function documentAnswerPassages(question: Question, turn?: AgentTurn): DocumentPassage[] {
  return turn &&
    turn.id === question.id &&
    question.status === 'chat' &&
    !question.withheld &&
    !question.cancel_requested &&
    !turn.withheld &&
    !turn.cancel_requested &&
    !['failed', 'cancelled'].includes(turn.status) &&
    !question.parts?.length &&
    !turn.question_ids.length
    ? (turn.document_evidence ?? [])
    : [];
}

export type DocumentReference = {
  id: string;
  number: number;
  name: string;
  quotes: DocumentPassage[];
};

/** The body and footer share one selection, so either button opens the same dialog. */
export type DocumentReferenceSelection = {
  documents: DocumentReference[];
  selectedId: string | null;
  dialogId: string;
  onSelect: (id: string | null) => void;
};

/** Number readable documents in their existing footer order, never by display name. */
export function documentReferences(
  passages: DocumentPassage[],
  unnamed: string,
): DocumentReference[] {
  const groups = new Map<string, DocumentPassage[]>();
  for (const passage of passages) {
    const group = groups.get(passage.document_id) ?? [];
    group.push(passage);
    groups.set(passage.document_id, group);
  }
  return [...groups].map(([id, quotes], index) => ({
    id,
    number: index + 1,
    name: quotes.find((quote) => quote.document_name)?.document_name || unnamed,
    quotes,
  }));
}

/** Only explicit source references with a currently readable saved excerpt get links. */
export function sectionDocuments(
  section: PublishedAnswerSection,
  documents: DocumentReference[],
): DocumentReference[] {
  if (section.kinds.length !== 1 || section.kinds[0] !== 'source') return [];
  const cited = new Set<string>();
  for (const reference of section.references) {
    if (reference.kind !== 'source') continue;
    const explicit = [
      reference.document_id,
      ...(reference.documents ?? []),
      ...(reference.sources ?? []).map((source) => source.document_id),
    ].filter((id): id is string => typeof id === 'string' && Boolean(id));
    // A direct document reference uses its document ID as the reference ID. A graph
    // reference needs its explicit documents; names and prose never establish a link.
    for (const id of explicit.length ? explicit : [reference.id]) cited.add(id);
  }
  return documents.filter((document) => cited.has(document.id));
}
