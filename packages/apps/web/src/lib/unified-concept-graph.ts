import type { ConceptGraph, ConceptInfo, ConceptLink, DocumentSource } from './concept-graph';
import type { ProjectGraphRead } from './project-graph';
import i18n from '../i18n';
import { shown, type TextForm } from './knowledge';

/**
 * A document node's words in the project's other languages, as its analysis prepared them
 * (the projection's `label@en`, `description@en` properties): forms a screen picks from.
 */
export function shownForms(
  properties: Record<string, unknown> | undefined,
): Record<string, TextForm> | undefined {
  const forms: Record<string, TextForm> = {};
  for (const [key, value] of Object.entries(properties ?? {})) {
    const [field, language] = key.split('@');
    if (!language || typeof value !== 'string' || !['label', 'description'].includes(field))
      continue;
    forms[language] ??= {
      label: '',
      description: '',
      synonyms: [],
      origin: 'generated',
      basis: '',
      needs_review: false,
    };
    forms[language][field as 'label' | 'description'] = value;
  }
  return Object.keys(forms).length ? forms : undefined;
}

/** A named thing's forms with its own name beside each ("Revenue (매출)"): its name is the
 * document's, never replaced (what it is found and matched by), its words in the screen's
 * language only read with it. */
export function besideOwn(
  forms: Record<string, TextForm> | undefined,
  own: string,
): Record<string, TextForm> | undefined {
  if (!forms) return forms;
  return Object.fromEntries(
    Object.entries(forms).map(([lang, form]) => [
      lang,
      form.label && form.label !== own ? { ...form, label: `${form.label} (${own})` } : form,
    ]),
  );
}

/** A graph node's words as the reader reads them: its form in the screen's language, as
 * its analysis prepared it (shownForms), else its own words; a named thing's beside its
 * own name (besideOwn). */
export function nodeText(node: {
  kind?: string;
  label: string;
  description?: string;
  properties?: Record<string, unknown>;
}): { label: string; description: string } {
  const forms = shownForms(node.properties);
  const { label, description } = shown({
    label: node.label,
    description: node.description ?? '',
    i18n: node.kind === 'entity' ? besideOwn(forms, node.label) : forms,
  });
  return { label, description };
}

/** Adapt the common graph to the existing map, without modifying an execution snapshot. */
export function unifiedConceptGraph(
  base: ConceptGraph,
  read: ProjectGraphRead,
): { graph: ConceptGraph; documents: DocumentSource[] } {
  const showDatabase = !read.filters?.origin || read.filters.origin === 'database';
  const concepts: ConceptInfo[] = showDatabase
    ? base.concepts.map((info) => ({ ...info, documents: [] }))
    : [];
  const byName = new Map(concepts.map((info) => [info.concept.name, info]));
  const aliases = new Map<string, string>();
  const nodes = new Map([...read.nodes, ...(read.context ?? [])].map((node) => [node.id, node]));
  for (const node of read.nodes) {
    if (node.kind === 'concept' && node.applied && byName.has(node.origin_id)) {
      aliases.set(node.id, node.origin_id);
      continue;
    }
    if (['table', 'column', 'metric', 'document'].includes(node.kind)) continue;
    aliases.set(node.id, node.id);
    const info: ConceptInfo = {
      projectNode: node,
      concept: {
        name: node.id,
        label: node.label,
        description: node.description,
        i18n:
          node.kind === 'entity'
            ? besideOwn(shownForms(node.properties), node.label)
            : shownForms(node.properties),
        synonyms: [],
        identifiers: [],
        bindings: [],
        key_size: 1,
        problems: [],
        source: `document:${node.provenance.find((p) => p.kind === 'source')?.document_id ?? ''}`,
      },
      bindings: [],
      identifiers: [],
      tables: [],
      records: [],
      metrics: [],
      terms: [],
      isolated: true,
      documents: [],
    };
    concepts.push(info);
    byName.set(node.id, info);
  }
  const documents = new Map<string, DocumentSource>();
  const links: ConceptLink[] = showDatabase ? [...base.links] : [];
  const linked = new Set(links.map((link) => JSON.stringify([link.from, link.to])));
  for (const edge of read.links) {
    if (edge.judgment !== 'confirmed') continue;
    const from = aliases.get(edge.subject),
      to = aliases.get(edge.object);
    if (from && to && from !== to) {
      const pair = JSON.stringify([from, to]);
      if (linked.has(pair)) continue;
      linked.add(pair);
      links.push({
        from,
        to,
        tables: [],
        relations: [],
        measured: false,
        stated: [
          {
            name: edge.id,
            label:
              edge.label ||
              i18n.t(`concepts:projectGraph.relations.${edge.kind}`, {
                defaultValue: i18n.t('concepts:projectGraph.connections'),
              }),
            description: '',
            domain: from,
            range: to,
            source: '',
          },
        ],
      });
      byName.get(from)!.isolated = false;
      byName.get(to)!.isolated = false;
    }
    const doc = nodes.get(edge.subject);
    if (doc?.kind === 'document' && to && ['explains', 'evidence_for'].includes(edge.kind)) {
      const record = documents.get(doc.origin_id) ?? {
        id: doc.origin_id,
        name: doc.label,
        summary: doc.description,
        concepts: [],
      };
      if (!record.concepts.includes(to)) record.concepts.push(to);
      documents.set(record.id, record);
      byName.get(to)!.documents.push(record.id);
    }
    const table = nodes.get(edge.object);
    if (doc?.kind === 'document' && table?.kind === 'table' && edge.kind === 'explains') {
      const record = documents.get(doc.origin_id) ?? {
        id: doc.origin_id,
        name: doc.label,
        summary: doc.description,
        concepts: [],
        tables: [],
      };
      record.tables ??= [];
      if (!record.tables.includes(table.origin_id)) record.tables.push(table.origin_id);
      documents.set(record.id, record);
    }
    if (
      from &&
      table?.kind === 'table' &&
      ['stored_in', 'structure_correspondence', 'explains'].includes(edge.kind)
    ) {
      const info = byName.get(from)!;
      if (info.projectNode && !info.tables.includes(table.origin_id))
        info.tables.push(table.origin_id);
    }
  }
  return {
    graph: {
      concepts,
      links,
      home: base.home,
      standaloneTables: read.nodes.filter((n) => n.kind === 'table').map((n) => n.origin_id),
    },
    documents: [...documents.values()],
  };
}
