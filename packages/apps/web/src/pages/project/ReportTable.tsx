import { useTranslation } from 'react-i18next';
import { ChevronDown } from 'lucide-react';
import { useRef, type ReactNode } from 'react';
import { scrollTable, useScrollEdges } from '../../components/useScrollEdges';
import './report-table.css';

// Only collapse rows whose first cell identifies them and whose last cell is
// a figure. Never parse or round the displayed text.
const figure = /^[+−-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?%?$/u;

export function ScrollTable({ children }: { children: ReactNode }) {
  const { t } = useTranslation('project');
  const ref = useRef<HTMLDivElement>(null);
  const edges = useScrollEdges(ref);
  return (
    <div
      className="report-table-original result-scroll"
      ref={ref}
      onKeyDown={scrollTable}
      role={edges.left || edges.right ? 'region' : undefined}
      aria-label={edges.left || edges.right ? t('answer.table') : undefined}
      tabIndex={edges.left || edges.right ? 0 : undefined}
      data-more-left={edges.left || undefined}
      data-more-right={edges.right || undefined}
    >
      {children}
    </div>
  );
}

export function ReportTable({
  headers,
  rows,
  children,
}: {
  headers: string[];
  rows: string[][];
  children: ReactNode;
}) {
  const last = headers.length - 1;
  const labels = headers.map((text) => text.trim().normalize().toLowerCase());
  if (
    headers.length < 5 ||
    headers.length > 9 ||
    rows.length < 2 ||
    rows.length > 12 ||
    labels.includes('') ||
    new Set(labels).size !== labels.length ||
    rows.some(
      (row) =>
        row.length !== headers.length ||
        !/[\p{L}\p{N}]/u.test(row[0]) ||
        !figure.test(row[last].trim()),
    ) ||
    new Set(rows.map((row) => row[0].trim().normalize())).size !== rows.length
  )
    return children;

  return (
    <>
      <ScrollTable>{children}</ScrollTable>
      <div className="report-table-compact">
        <div className="report-table-head" aria-hidden="true">
          <span>{headers[0]}</span>
          <span>{headers[last]}</span>
        </div>
        {rows.map((row) => (
          <details key={row[0]}>
            <summary>
              <span>
                <span className="visually-hidden">{headers[0]} </span>
                {row[0]}
              </span>
              <span>
                <span className="visually-hidden">{headers[last]} </span>
                {row[last]}
              </span>
              <ChevronDown size={16} aria-hidden="true" />
            </summary>
            <dl>
              {headers.slice(1, last).map((label, index) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>{row[index + 1]}</dd>
                </div>
              ))}
            </dl>
          </details>
        ))}
      </div>
    </>
  );
}
