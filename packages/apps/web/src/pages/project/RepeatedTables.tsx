import { ChevronDown, Table2 } from 'lucide-react';
import { createContext, Fragment, useContext, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { DrawnTable } from './drawn-tables';
import { plainTable, reportNodes } from './report-blocks';
import './repeated-tables.css';

/** The results drawn as tables above a reply, none where nothing is. */
export const DrawnTables = createContext<DrawnTable[]>([]);

const plain = (text: string) => text.normalize().replace(/\s+/g, ' ').trim();

/** Whether a reply's table is `drawn` again: the same columns, every row in its place and every
 * cell written alike. One digit more or less, another name for a column, and it is not. */
function repeats(
  { headers, rows }: NonNullable<ReturnType<typeof plainTable>>,
  { columns, rows: above }: DrawnTable,
) {
  const names = columns.map(plain);
  const at = headers.map((header) => names.indexOf(plain(header)));
  return (
    rows.length === above.length &&
    headers.length === columns.length &&
    new Set(names).size === names.length &&
    new Set(at).size === at.length &&
    !at.includes(-1) &&
    rows.every((row, r) => row.every((cell, i) => plain(cell) === plain(above[r][at[i]])))
  );
}

/** The drawn tables a node of a reply writes again; none where it is no table, or its own. */
export function repeatsOf(node: ReactNode, drawn: DrawnTable[]): DrawnTable[] {
  const table = plainTable(node);
  return table ? drawn.filter((one) => repeats(table, one)) : [];
}

/** A table that stands above its reply already waits behind one line, in its place, and
 * opens there. */
export function RepeatedTable({ same, children }: { same: DrawnTable[]; children: ReactNode }) {
  const { t } = useTranslation('agent');
  const place = same.length === 1 ? same[0].place : undefined;
  return (
    <details className="repeated-table">
      <summary>
        <Table2 size={14} aria-hidden="true" />
        <span>{place ? t('report.repeatedAt', { place }) : t('report.repeated')}</span>
        <ChevronDown size={14} aria-hidden="true" />
      </summary>
      {children}
    </details>
  );
}

/** A reply as it was written, but for the tables it repeats. What is copied is the reply. */
export function WithoutRepeats({ drawn, children }: { drawn: DrawnTable[]; children: ReactNode }) {
  return reportNodes(children).map((node, i) => {
    const same = repeatsOf(node, drawn);
    if (!same.length) return <Fragment key={i}>{node}</Fragment>;
    return (
      <RepeatedTable key={i} same={same}>
        {node}
      </RepeatedTable>
    );
  });
}

/** The same, under the results the page has drawn (DrawnTables). */
export function UnderDrawnTables({ children }: { children: ReactNode }) {
  return <WithoutRepeats drawn={useContext(DrawnTables)}>{children}</WithoutRepeats>;
}
