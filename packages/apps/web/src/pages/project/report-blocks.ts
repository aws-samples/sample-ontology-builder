import { Children, Fragment, isValidElement, type ReactNode } from 'react';
import { answerColumns, cellText } from '../../lib/answer-columns';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { resultForm } from './result-form';

// Work on the existing safe markdown tree. Text outside the narrow shapes
// below keeps its original nodes, including link and image handling.
const element = (node: ReactNode) =>
  isValidElement<{ node?: { tagName: string }; children?: ReactNode }>(node) ? node : null;
function tag(node: ReactNode) {
  const el = element(node);
  return typeof el?.type === 'string' ? el.type : el?.props.node?.tagName;
}
function parts(node: ReactNode) {
  return Children.toArray(element(node)?.props.children).filter((item) => item !== '\n');
}
function plain(node: ReactNode): string | null {
  if (typeof node === 'string') return node;
  if (!['strong', 'code', 'em'].includes(tag(node) ?? '')) return null;
  const text = parts(node).map(plain);
  return text.includes(null) ? null : text.join('');
}
function label(node: ReactNode) {
  const cells = parts(node);
  if (tag(node) === 'p' && cells.length === 1 && tag(cells[0]) === 'strong') return plain(cells[0]);
  if (/^h[1-6]$/.test(tag(node) ?? '') && cells.length === 1) return plain(cells[0]);
  return null;
}

export type Block = { title: string; body: ReactNode[] };
export function reportNodes(tree: ReactNode) {
  return element(tree)?.type === Fragment ? parts(tree) : Children.toArray(tree);
}
export function reportBlocks(tree: ReactNode) {
  const nodes = reportNodes(tree);
  const intro: ReactNode[] = [];
  const blocks: Block[] = [];
  for (const node of nodes) {
    const title = label(node);
    if (title) blocks.push({ title, body: [] });
    else (blocks.at(-1)?.body ?? intro).push(node);
  }
  if (
    !intro.length ||
    blocks.length < 2 ||
    blocks.some((b) => !b.body.length) ||
    !blocks.some((b) => b.body.some((node) => tag(node) === 'table'))
  )
    return null;
  return { intro, blocks };
}

export function plainTable(table: ReactNode) {
  if (tag(table) !== 'table') return null;
  const [head, body] = parts(table);
  if (tag(head) !== 'thead' || tag(body) !== 'tbody') return null;
  const cells = (row: ReactNode) =>
    parts(row).map((cell) => {
      const items = parts(cell);
      return items.length === 1 ? plain(items[0]) : null;
    });
  const headers = cells(parts(head)[0]);
  const rows = parts(body).map(cells);
  const valid = (items: (string | null)[]): items is string[] =>
    items.length === headers.length && items.every((item) => item?.trim());
  if (!valid(headers) || !rows.every(valid) || !rows.length) return null;
  return { headers, rows };
}

// A single unambiguous result of measures, never a first row picked out of a list.
export function headline(results: Question[]) {
  const figures = results.flatMap(({ answer, question, id }) => {
    if (!answer || answer.rows.length !== 1 || answer.spec?.dimensions.length) return [];
    const formats = answerColumns(answer);
    if (
      resultForm(answer, formats) !== 'figures' ||
      answer.columns.length !== answer.rows[0].length ||
      new Set(answer.columns).size !== answer.columns.length ||
      answer.rows[0].some((value) => value === null || !/^\d{1,6}$/.test(value)) ||
      formats.some((format) => format.reading !== 'number' || format.decimals)
    )
      return [];
    return [
      answer.columns.map((label, i) => ({
        label,
        id,
        scope: question,
        basis: countBasis(answer, label),
        raw: answer.rows[0][i],
        value: cellText(answer.rows[0][i], formats[i], true),
      })),
    ];
  });
  return figures.length === 1 ? figures[0] : [];
}

// A shared name and an equal sum alone are not a link between two results.
// When the visible measure or population differs, keep separate bars and total.
function countBasis(answer: Answer, label: string) {
  const { spec, read } = answer;
  const matches = spec?.measures.filter((m) => m.label === label);
  if (!spec || matches?.length !== 1 || spec.top || read?.ratios?.length) return null;
  const [measure] = matches;
  if (
    measure.divide_by ||
    measure.derive ||
    (measure.aggregation && !['count', 'count_distinct'].includes(measure.aggregation))
  )
    return null;
  return JSON.stringify([
    answer.knowledge_version,
    answer.scope_selection,
    measure.metric,
    measure.aggregation,
    measure.table,
    measure.column,
    measure.filters ?? [],
    measure.rows_in ?? [],
    spec.period,
    spec.filters ?? [],
    spec.records_from,
    read?.periods,
    read?.filters,
    read?.population,
    read?.membership,
    read?.rules,
  ]);
}

// A plain integer carries no scale. Preserve the counter in a localized
// count label, never a currency or multiplier supplied only by the prose.
function countUnit(answer: Answer, unit: string, snapshot?: KnowledgeSnapshot) {
  if (!unit) return true;
  const label = answer.columns[1];
  const counter = /(?:^|\s)(건)수$|(件)数$/u.exec(label);
  if (!counter || unit !== (counter[1] ?? counter[2]) || answer.read?.ratios?.length) return false;
  if (!answer.spec) return true;
  const measures = answer.spec.measures.filter((m) => m.label === label);
  if (measures.length !== 1) return false;
  const [measure] = measures;
  // The denominator affects the basis for combining a breakdown with
  // a total. It does not itself convert an integer counter into a percent.
  if (measure.derive) return false;
  const metric =
    snapshot?.version === answer.knowledge_version
      ? snapshot.metrics.find((m) => m.id === measure.metric)
      : undefined;
  const aggregation = metric?.aggregation ?? measure.aggregation;
  return (
    !metric?.divide_by &&
    (!aggregation || aggregation === 'count' || aggregation === 'count_distinct')
  );
}

// Keep the author's category order. A chart may only replace a plain list
// when one visible result has exactly the same keys and unscaled counts.
export function distribution(
  { title, body }: Block,
  results: Question[],
  snapshot?: KnowledgeSnapshot,
) {
  if (body.length !== 1 || tag(body[0]) !== 'ul') return null;
  const items = parts(body[0]);
  if (items.length < 2 || items.length > 8) return null;
  const data: { label: string; count: string; unit: string }[] = [];
  const labels = new Set<string>();
  for (const item of items) {
    const text = parts(item);
    if (text.length !== 1 || typeof text[0] !== 'string') return null;
    const match = /^([^:：]+)[:：]\s*(\d+)([\p{L}]*)$/u.exec(text[0]);
    if (!match || !Number.isSafeInteger(Number(match[2]))) return null;
    const [, label, count, unit] = match;
    labels.add(label);
    data.push({ label, count, unit });
  }
  if (labels.size !== items.length || data.some((d) => d.unit !== data[0].unit)) return null;
  const matches = results.filter(
    ({ answer }) =>
      answer &&
      answer.columns.length === 2 &&
      answer.columns[1] &&
      title.trimEnd().endsWith(answer.columns[1]) &&
      answer.rows.length === data.length &&
      data.every(({ label, count }) =>
        answer.rows.some(([key, value]) => label === key && count === value),
      ),
  );
  const answer = matches.length === 1 ? matches[0].answer : null;
  if (!answer || !data.some((d) => Number(d.count) > 0)) return null;
  const format = answerColumns(answer, snapshot)[1];
  const reading = answer.column_readings?.[1];
  if (
    (reading && reading !== 'number') ||
    format.reading !== 'number' ||
    format.decimals ||
    !countUnit(answer, data[0].unit, snapshot)
  )
    return null;
  const measure = answer.columns[1];
  return { id: matches[0].id, measure, data, basis: countBasis(answer, measure) };
}

// Only the opening glossary is collapsible. Do not infer a glossary from
// its position alone: require several document terms in the list itself.
export function isGlossary({ body }: Block, results: Question[]) {
  if (body.length !== 1 || tag(body[0]) !== 'ul') return false;
  const text = parts(body[0]).flatMap(parts).map(plain).join(' ');
  const terms = new Set(
    results.flatMap(({ answer }) => (answer?.evidence ?? []).map((e) => e.about)),
  );
  const matched = new Set<string>();
  for (const term of terms) {
    const alias = /\([A-Z][A-Z0-9]+\)$/.exec(term)?.[0];
    if (term.length >= 3 && text.includes(term)) matched.add(term);
    else if (alias && text.includes(alias)) matched.add(alias);
  }
  return matched.size >= 2;
}
