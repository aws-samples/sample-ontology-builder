import type { DocumentAnalysis, Evidence, Mark } from '../../lib/documents';

/** The analysis panel's tabs. */
export type Tab =
  'summary' | 'page' | 'entities' | 'relations' | 'statements' | 'proposals' | 'connections';
/** What is chosen on the right; its words light up on the left. */
export type Chosen = {
  kind: 'entity' | 'relation' | 'statement' | 'proposal' | 'finding';
  id: string;
} | null;

/** The evidence of what is chosen: where its words are. */
export function evidenceOf(analysis: DocumentAnalysis, chosen: Chosen): Evidence[] {
  if (!chosen) return [];
  if (chosen.kind === 'finding')
    return analysis.overview?.findings[Number(chosen.id)]?.evidence ?? [];
  if (chosen.kind === 'entity') {
    const e = analysis.entities.find((x) => x.id === chosen.id);
    return e ? [...e.mentions, ...e.attributes.map((a) => a.evidence)] : [];
  }
  if (chosen.kind === 'relation') {
    const r = analysis.relations.find((x) => x.id === chosen.id);
    return r ? [r.evidence] : [];
  }
  if (chosen.kind === 'statement') {
    const st = analysis.statements.find((x) => x.id === chosen.id);
    return st ? [st.evidence] : [];
  }
  const p = [...analysis.class_proposals, ...analysis.relation_proposals].find(
    (x) => x.name === chosen.id,
  );
  return p?.evidence ?? [];
}

/** The evidence, and an Office file's own words again on the page its rendering drew them:
 * a box there, with no place in that page's text (its words are the file's, not the page's). */
export function shown(evidence: Evidence): Evidence[] {
  if (!evidence.page) return [evidence];
  const { segment, box } = evidence.page;
  return [evidence, { ...evidence, segment, box, start: 0, end: 0, page: null }];
}

/** Where a claim is best seen: the page that draws it, else where it was read. */
export const seenAt = (evidence: Evidence) => evidence.page?.segment ?? evidence.segment;

export function marksFor(analysis: DocumentAnalysis, chosen: Chosen): Mark[] {
  // Every mention is marked faintly, so the document shows what was read in it.
  const marks: Mark[] = analysis.entities.flatMap((e) =>
    e.mentions.flatMap(shown).map((evidence) => ({
      evidence,
      id: `entity:${e.id}`,
      active: chosen?.kind === 'entity' && chosen.id === e.id,
    })),
  );
  const lit = (evidence: Evidence, id: string) => {
    for (const each of shown(evidence)) marks.push({ evidence: each, id, active: true });
  };
  if (chosen?.kind === 'finding') {
    for (const evidence of evidenceOf(analysis, chosen)) lit(evidence, `finding:${chosen.id}`);
  }
  if (chosen?.kind === 'entity') {
    const entity = analysis.entities.find((e) => e.id === chosen.id);
    entity?.attributes.forEach((a) => lit(a.evidence, `entity:${entity.id}`));
  }
  if (chosen?.kind === 'relation') {
    const relation = analysis.relations.find((r) => r.id === chosen.id);
    if (relation) lit(relation.evidence, `relation:${relation.id}`);
  }
  if (chosen?.kind === 'statement') {
    const statement = analysis.statements.find((s) => s.id === chosen.id);
    if (statement) lit(statement.evidence, `statement:${statement.id}`);
  }
  if (chosen?.kind === 'proposal') {
    const proposal = [...analysis.class_proposals, ...analysis.relation_proposals].find(
      (p) => p.name === chosen.id,
    );
    proposal?.evidence.forEach((e) => lit(e, `proposal:${proposal.name}`));
  }
  return marks;
}
