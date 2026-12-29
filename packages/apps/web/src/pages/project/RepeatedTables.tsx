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

/** A reply as it was written, but for a table that stands above it already: that one waits
 * behind one line, in its place, and opens there. What is copied is the reply itself. */
export function WithoutRepeats({ drawn, children }: { drawn: DrawnTable[]; children: ReactNode }) {
  const { t } = useTranslation('agent');
  return reportNodes(children).map((node, i) => {
    const table = plainTable(node);
    const same = table ? drawn.filter((one) => repeats(table, one)) : [];
    if (!same.length) return <Fragment key={i}>{node}</Fragment>;
    const place = same.length === 1 ? same[0].place : undefined;
    return (
      <details key={i} className="repeated-table">
        <summary>
          <Table2 size={14} aria-hidden="true" />
          <span>{place ? t('report.repeatedAt', { place }) : t('report.repeated')}</span>
          <ChevronDown size={14} aria-hidden="true" />
        </summary>
        {node}
      </details>
    );
  });
}

/** The same, under the results the page has drawn (DrawnTables). */
export function UnderDrawnTables({ children }: { children: ReactNode }) {
  return <WithoutRepeats drawn={useContext(DrawnTables)}>{children}</WithoutRepeats>;
}
