import { cellText, figure, type ColumnFormat } from './answer-columns';
import { SHORT_FROM, wholeDigits } from './format';
import type { Answer } from './questions';

/**
 * An answer as it leaves the screen: one small tree of its parts, written as HTML (real
 * paragraphs and tables, for mail, a document or a spreadsheet) and as plain text (for a
 * messenger). Both come from the one tree, so neither can say what the other does not.
 */
export type CopyElement = {
  /** An HTML element's name; one the two forms do not know gives its children alone. */
  tag: string;
  children: CopyNode[];
  /** A link's address. */
  href?: string;
  /** An ordered list's first number. */
  start?: number;
  /** A cell of digits, or of words a spreadsheet must not read as a number or a date. */
  cell?: 'number' | 'text';
  /** What stands in the plain text instead: a row of figures is cells or lines. */
  text?: CopyNode[];
};
export type CopyNode = string | CopyElement;
export type Copied = { text: string; html: string };

export const el = (
  tag: string,
  children: CopyNode[],
  more: Omit<CopyElement, 'tag' | 'children'> = {},
): CopyElement => ({ tag, children, ...more });

const HEADING = /^h[1-6]$/;
const BLOCKS = new Set(['p', 'ul', 'ol', 'blockquote', 'pre', 'table', 'hr']);
const isBlock = (node: CopyNode): node is CopyElement =>
  typeof node !== 'string' && (BLOCKS.has(node.tag) || HEADING.test(node.tag));

/** A value on one line: a tab or a line break in it would open another cell or row. */
const oneLine = (value: string) => value.replace(/[\t\r\n\u2028\u2029]+/g, ' ').trim();

/** A line of the source broken for its writer is one line to its reader. */
const soft = (value: string) => value.replace(/[ \t]*\r?\n[ \t]*/g, ' ');

function words(nodes: CopyNode[]): string {
  return nodes
    .map((node) => {
      if (typeof node === 'string') return soft(node);
      if (node.tag === 'br') return '\n';
      const said = words(node.children);
      // The address goes with the link's words, unless they are the address.
      return node.tag === 'a' && node.href && !said.includes(node.href)
        ? `${said} (${node.href})`
        : said;
    })
    .join('');
}

const raw = (nodes: CopyNode[]): string =>
  nodes.map((node) => (typeof node === 'string' ? node : raw(node.children))).join('');

/** The rows under a table's own head and body, in order. */
function rowsOf(table: CopyElement): CopyElement[] {
  return table.children.flatMap((child) =>
    typeof child === 'string' ? [] : child.tag === 'tr' ? [child] : rowsOf(child),
  );
}

function block(node: CopyElement): string {
  if (node.text) return flow(node.text, '\n');
  if (node.tag === 'pre') return raw(node.children).replace(/\n$/, '');
  if (node.tag === 'blockquote') return flow(node.children, '\n\n');
  if (node.tag === 'hr') return '';
  if (node.tag === 'table')
    return rowsOf(node)
      .map((row) =>
        row.children
          .flatMap((cell) => (typeof cell === 'string' ? [] : [oneLine(words(cell.children))]))
          .join('\t'),
      )
      .join('\n');
  if (node.tag === 'ul' || node.tag === 'ol')
    return node.children
      .flatMap((item) => (typeof item === 'string' ? [] : [item]))
      .map((item, index) => {
        const mark = node.tag === 'ol' ? `${(node.start ?? 1) + index}. ` : '• ';
        // What follows an item's first line stands under its words, not under its mark.
        const said = flow(item.children, '\n').replaceAll('\n', `\n${' '.repeat(mark.length)}`);
        return `${mark}${said}`.trimEnd();
      })
      .join('\n');
  return words(node.children).trim();
}

/** Blocks one after another; words standing between them make a paragraph of their own. */
function flow(nodes: CopyNode[], between: string): string {
  const parts: string[] = [];
  let loose: CopyNode[] = [];
  const close = () => {
    parts.push(words(loose).trim());
    loose = [];
  };
  for (const node of nodes) {
    if (!isBlock(node)) loose.push(node);
    else {
      close();
      parts.push(block(node));
    }
  }
  close();
  return parts.filter(Boolean).join(between);
}

/** The tree as plain text: no mark of its source, a table's cells apart by tabs. */
export const copiedText = (nodes: CopyNode[]): string => flow(nodes, '\n\n');

const ESCAPED: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};
const escaped = (value: string) => value.replace(/[&<>"']/g, (mark) => ESCAPED[mark]);

const AS_IT_IS = new Set([
  ...['p', 'strong', 'em', 'del', 'code', 'pre', 'ul', 'li', 'blockquote'],
  ...['thead', 'tbody', 'tr'],
]);
// Lines a pasted table keeps wherever it goes: many mail and document programs draw none.
const TABLE = 'border="1" cellspacing="0" cellpadding="6" style="border-collapse:collapse"';
// A line break within one cell: Excel opens another row at any other.
const SAME_CELL = '<br style="mso-data-placement:same-cell">';

function markup(node: CopyNode, within?: 'pre' | 'cell'): string {
  if (typeof node === 'string') {
    if (within === 'pre') return escaped(node);
    if (within === 'cell') return escaped(node).replace(/\r\n|[\r\n\u2028\u2029]/g, SAME_CELL);
    return escaped(soft(node));
  }
  const { tag } = node;
  const inner = (as = within) => node.children.map((child) => markup(child, as)).join('');
  if (tag === 'br') return within === 'cell' ? SAME_CELL : '<br>';
  if (tag === 'hr') return '<hr>';
  if (tag === 'pre') return `<pre>${inner('pre')}</pre>`;
  if (tag === 'table') return `<table ${TABLE}>${inner()}</table>`;
  if (tag === 'th' || tag === 'td') {
    // Excel reads "001" as 1 and "3-1" as a day unless the cell is said to be words.
    const style =
      node.cell === 'number'
        ? ' style="text-align:right"'
        : node.cell === 'text'
          ? ` style="mso-number-format:'\\@'"`
          : '';
    return `<${tag}${style}>${inner('cell')}</${tag}>`;
  }
  // A heading keeps its weight, not its size: it is a line of someone's mail now.
  if (HEADING.test(tag)) return `<p><strong>${inner()}</strong></p>`;
  if (tag === 'ol')
    return `<ol${node.start && node.start !== 1 ? ` start="${node.start}"` : ''}>${inner()}</ol>`;
  if (tag === 'a' && node.href) {
    // As on the screen, a link names the host it goes to.
    const { host } = new URL(node.href);
    const named = words(node.children).includes(host) ? '' : ` (${escaped(host)})`;
    return `<a href="${escaped(node.href)}">${inner()}</a>${named}`;
  }
  return AS_IT_IS.has(tag) ? `<${tag}>${inner()}</${tag}>` : inner();
}

/** The tree as HTML of plain elements; whatever a value or a name holds is only words. */
export const copiedHtml = (nodes: CopyNode[]): string => nodes.map((node) => markup(node)).join('');

export const copied = (nodes: CopyNode[]): Copied => ({
  text: copiedText(nodes),
  html: copiedHtml(nodes),
});

/**
 * A cell as the card writes it, but every digit where the card has a short unit (1.84억,
 * 184M): a spreadsheet cannot add those up, nor another reader check them.
 */
export function copiedCell(value: string | null, format: ColumnFormat): string {
  const number = figure(value, format);
  return number !== null &&
    format.reading === 'number' &&
    format.decimals == null &&
    Math.abs(number) >= SHORT_FROM
    ? wholeDigits(value!)
    : cellText(value, format);
}

/** An answer's rows as a table: its columns' names, then every row the answer holds. */
export function copiedTable(
  { columns, rows }: Pick<Answer, 'columns' | 'rows'>,
  formats: ColumnFormat[],
): CopyElement {
  // A column of figures stands right, its name and its empty cells with it.
  const row = (tag: 'th' | 'td', values: string[]) =>
    el(
      'tr',
      values.map((value, index) => {
        const { kind, numeric } = formats[index];
        return el(tag, [value], { cell: kind === 'measure' && numeric ? 'number' : 'text' });
      }),
    );
  return el('table', [
    el('thead', [row('th', columns)]),
    el(
      'tbody',
      rows.map((values) =>
        row(
          'td',
          values.map((value, index) => copiedCell(value, formats[index])),
        ),
      ),
    ),
  ]);
}
