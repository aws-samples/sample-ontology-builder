/**
 * A table whose columns cannot all fit is shared out by the browser in proportion to
 * what each column holds, and a column of Korean or Japanese text has no shortest word
 * to stop at: beside a long path or identifier it is squeezed to a letter or two per line.
 *
 * Two things are done to every table cell, at build time:
 * - it is given a smallest width: its own text on one line when that is short, and CAP
 *   letters otherwise;
 * - long inline code may wrap after a slash or an underscore, so a path or an identifier
 *   breaks between its parts (the stylesheet lets it break anywhere only as a last resort).
 */
const CAP = 8;
const LONG_CODE = 16;

/** Letters that take a full em: Hangul, kana, Han, and full-width forms. */
const WIDE = /[\u1100-\u11ff\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uff60\uffe0-\uffe6]/;

function text(node) {
  if (node.type === 'text') return node.value;
  return (node.children ?? []).map(text).join('');
}

/** The width of a line of `words` in em, counted generously. */
function ems(words) {
  let width = 0;
  for (const letter of words) width += WIDE.test(letter) ? 1 : 0.62;
  return width;
}

/** The text of a code span with a place to wrap after each slash and underscore. */
function wrappable(code) {
  if (text(code).length < LONG_CODE) return;
  code.children = code.children.flatMap((child) => {
    if (child.type !== 'text') return [child];
    const parts = child.value.split(/(?<=[/_])(?=.)/);
    return parts.flatMap((part, index) =>
      index === 0
        ? [{ type: 'text', value: part }]
        : [{ type: 'element', tagName: 'wbr', properties: {}, children: [] }, { type: 'text', value: part }],
    );
  });
}

function codes(node, visit) {
  if (node.type === 'element' && node.tagName === 'code') visit(node);
  else for (const child of node.children ?? []) codes(child, visit);
}

function cells(node) {
  if (node.type === 'element' && (node.tagName === 'td' || node.tagName === 'th')) {
    const width = Math.min(CAP, ems(text(node).trim()));
    if (width > 0) {
      const style = node.properties?.style ? `${node.properties.style};` : '';
      node.properties = { ...node.properties, style: `${style}min-width:${width.toFixed(1)}em` };
    }
    codes(node, wrappable);
    return;
  }
  for (const child of node.children ?? []) cells(child);
}

export function rehypeTableCells() {
  return (tree) => cells(tree);
}
