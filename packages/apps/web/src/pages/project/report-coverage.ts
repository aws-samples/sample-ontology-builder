import type { ReactNode } from 'react';
import { answerColumns, cellText } from '../../lib/answer-columns';
import { answerTrend } from '../../lib/answer-trend';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { comparisonRanks, supportedRanks } from './comparison-ranks';
import { plainTable } from './report-blocks';

type Table = NonNullable<ReturnType<typeof plainTable>>;
export type ExtraFields = { key: string; headers: string[]; rows: string[][] };

// A source ID is not interchangeable with a number, a rounded percentage or a
// similarly spelt label. Only allow an alias explicitly written in the header.
function projections(answer: Answer, table: Table, rich: boolean) {
  const indices = table.headers.map((label) => {
    const hits = answer.columns.flatMap((name, i) =>
      name === label ||
      (rich && /^[A-Z][A-Z0-9]+$/u.test(label) && name.endsWith(' (' + label + ')'))
        ? [i]
        : [],
    );
    return hits.length === 1 ? hits[0] : -1;
  });
  const mapped = indices.filter((i) => i !== -1);
  if (
    answer.rows.length > 1 &&
    new Set(answer.rows.map((row) => JSON.stringify(row))).size !== answer.rows.length
  )
    return null;
  if (!mapped.length || new Set(mapped).size !== mapped.length) return null;
  if (
    mapped.length < answer.columns.length &&
    (!rich || mapped.length !== indices.length || mapped.length < 2)
  )
    return null;
  return indices;
}

function extraFields(answer: Answer, key: number, shown: number[], values: string[][]) {
  const indices = answer.columns.map((_, i) => i).filter((i) => !shown.includes(i));
  if (!indices.length) return true;
  const keys = values.map((row) => row[key]);
  if (
    answer.rows.some((row) => row[key] === null) ||
    keys.some((s) => !s) ||
    new Set(keys).size !== keys.length
  )
    return false;
  return {
    key: answer.columns[key],
    headers: indices.map((i) => answer.columns[i]),
    rows: values.map((row) => [row[key], ...indices.map((i) => row[i])]),
  };
}

function match(
  answer: Answer,
  table: Table,
  rich: boolean,
  values: string[][],
): boolean | ExtraFields {
  if (
    answer.rows.length !== table.rows.length ||
    new Set(table.headers).size !== table.headers.length
  )
    return false;
  const ranks = rich && comparisonRanks(table.headers, table.rows);
  if (ranks) {
    const checked = supportedRanks(ranks, [answer]);
    const key = answer.columns.indexOf(ranks.key);
    if (!checked || !ranks.entries.every((entry, index) => values[index][key] === entry.id))
      return false;
    const shown = [
      key,
      ...[ranks.left, ranks.right].flatMap((label) => [
        answer.columns.indexOf(label),
        answer.columns.findIndex(
          (s) =>
            s.startsWith(label) && s.slice(label.length).trim().replace(/^の/u, '') === checked.tag,
        ),
      ]),
    ];
    if (shown.includes(-1)) return false;
    return extraFields(answer, key, shown, values);
  }

  const columns = projections(answer, table, rich);
  if (!columns) return false;
  for (const [row, cells] of table.rows.entries()) {
    for (const [j, i] of columns.entries()) {
      if (i < 0) continue;
      // Comparing a set of digits across the row would let swapped amounts,
      // missing identifiers or a number in a URL conceal a real result.
      if (answer.rows[row][i] === null || cells[j] !== values[row][i]) return false;
    }
  }
  return extraFields(answer, columns[0], columns, values);
}

/** Only a rendered table can replace a table. The successful match includes
 * every source row in order. Extra fields stay accessible at their row key.
 * A missing or ambiguous match keeps the complete, scoped results visible. */
export function reportCoverage(
  nodes: ReactNode[],
  results: Question[],
  snapshot: KnowledgeSnapshot | undefined,
  overview?: Set<string>,
) {
  const tables = nodes.flatMap((node) => {
    const table = plainTable(node);
    return table ? [{ node, table }] : [];
  });
  const signatures = new Set<string>();
  const extras = new Map<ReactNode, ExtraFields>();
  for (const { answer, id } of results) {
    if (!answer) return null;
    const signature = JSON.stringify(
      answer.columns.map((s) => s.trim().normalize().toLowerCase()).sort(),
    );
    if (signatures.has(signature)) return null;
    signatures.add(signature);
    if (overview?.has(id)) continue;
    const formats = answerColumns(answer, snapshot);
    if (
      answerTrend(
        answer,
        formats,
        formats.findIndex((f) => f.kind === 'measure'),
      )
    )
      return null;
    const values = answer.rows.map((row) =>
      row.map((value, i) => cellText(value, formats[i], formats[i].decimals == null)),
    );
    const matched = tables.flatMap(({ node, table }) => {
      const detail = match(answer, table, Boolean(overview), values);
      return detail ? [{ node, detail }] : [];
    });
    if (matched.length !== 1) return null;
    const { node, detail } = matched[0];
    if (typeof detail !== 'boolean') {
      if (extras.has(node)) return null;
      extras.set(node, detail);
    }
  }
  return extras;
}
