import { locale } from '../../i18n';
import {
  shown,
  tableTitle,
  type KnowledgeSnapshot,
  type TableKnowledge,
} from '../../lib/knowledge';

const tableIds = /(?<![A-Za-z0-9_])table_[0-9a-f]{32}(?![A-Za-z0-9_])/g;
const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

function tableLabel(table: TableKnowledge, language: string, source = false) {
  return tableTitle({
    ...table,
    label: shown(table, language).label,
    i18n: {},
    source_name: source ? table.source_name : '',
  });
}

/** Display only. Saved questions and their server-side identifiers stay unchanged. */
export function questionLabels(
  text: string,
  snapshot?: KnowledgeSnapshot,
  context = text,
  language = locale(),
): string {
  if (!snapshot) return text;
  const mentioned = new Set([...`${context}\n${text}`.matchAll(tableIds)].map((match) => match[0]));
  const tables = snapshot.tables.filter((table) => mentioned.has(table.id));
  if (!tables.length) return text;
  const titles = new Map(tables.map((table) => [table.id, tableLabel(table, language)]));
  const identifiers = new Map<string, string>();
  const columns = new Map<string, Set<string>>();
  for (const table of tables) {
    const base = titles.get(table.id)!;
    const duplicate = tables.some(
      (other) => other.id !== table.id && titles.get(other.id) === base,
    );
    const title = duplicate ? tableLabel(table, language, true) : base;
    identifiers.set(table.id, title);
    for (const column of table.columns) {
      const label = shown(column, language).label || column.name;
      identifiers.set(`${table.id}.${column.name}`, `${title} · ${label}`);
      const labels = columns.get(column.name) ?? new Set<string>();
      labels.add(label);
      columns.set(column.name, labels);
    }
  }
  const wrapped = new Map<string, string>();
  for (const [name, labels] of columns) {
    // A bare English word may be prose or a value. Only explicit identifier
    // delimiters are replaced, and only when the referenced tables agree.
    if (labels.size !== 1) continue;
    const label = [...labels][0];
    if (label === name) continue;
    wrapped.set(`(${name})`, `(${label})`);
    wrapped.set(`\`${name}\``, `\`${label}\``);
  }
  const alternatives = (values: Iterable<string>) =>
    [...values]
      .sort((a, b) => b.length - a.length)
      .map(escape)
      .join('|');
  const known = `(?<![A-Za-z0-9_.])(?:${alternatives(identifiers.keys())})(?![A-Za-z0-9_.])`;
  const pattern = new RegExp(
    wrapped.size ? `(?:${alternatives(wrapped.keys())})|${known}` : known,
    'g',
  );
  // One pass prevents a label that happens to contain identifier-like text from
  // being recursively reinterpreted as another reference.
  const parenthetical = new Set<string>();
  const display = text.replace(pattern, (match, offset: number) => {
    const replacement = wrapped.get(match) ?? identifiers.get(match) ?? match;
    if (match.startsWith('(') && match.endsWith(')')) parenthetical.add(replacement.slice(1, -1));
    else if (text[offset - 1] === '(' && text[offset + match.length] === ')')
      parenthetical.add(replacement);
    return replacement;
  });
  // Remove only an exact duplicate introduced by a known parenthetical reference.
  if (!parenthetical.size) return display;
  const repeated = new RegExp(`(${alternatives(parenthetical)})\\s*\\(\\1\\)`, 'g');
  return display.replace(repeated, '$1');
}
