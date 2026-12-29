import {
  BookOpen,
  ChartNoAxesCombined,
  ChevronDown,
  FileText,
  LayoutDashboard,
} from 'lucide-react';
import { Fragment, createContext, useContext, useMemo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { WithoutRepeats } from './RepeatedTables';
import { reportTables, StoredReport } from './StoredReport';
import { reportCoverage, type ExtraFields } from './report-coverage';
import type { Question } from '../../lib/questions';
import { comparisonRanks, supportedRanks } from './comparison-ranks';
import { RankComparison } from './RankComparison';
import { ReportTable, ScrollTable } from './ReportTable';
import {
  distribution,
  headline,
  isGlossary,
  plainTable,
  reportBlocks,
  reportNodes,
} from './report-blocks';
import './answer-report.css';

export const ReportSource = createContext<{ snapshot?: KnowledgeSnapshot } | null>(null);
export const ReportResults = createContext<Question[] | null>(null);

function TableBlock({ node }: { node: ReactNode }) {
  const sources = useContext(ReportResults);
  const table = plainTable(node);
  if (!table) return node;
  const { headers, rows } = table;
  const ranks =
    rows.length >= 2 &&
    rows.length <= 12 &&
    rows.every((r) => r[0].length <= 18) &&
    comparisonRanks(headers, rows);
  const checked =
    ranks &&
    sources &&
    supportedRanks(
      ranks,
      sources.flatMap((r) => (r.answer ? [r.answer] : [])),
    );
  if (
    checked &&
    checked.entries.every(
      (e) => e.a < 10000 && e.b < 10000 && e.valueA.length <= 12 && e.valueB.length <= 12,
    )
  ) {
    return <RankComparison comparison={checked}>{node}</RankComparison>;
  }
  return <ReportTable {...table}>{node}</ReportTable>;
}

function ExtraTable({ data }: { data: ExtraFields }) {
  return (
    <details className="report-extra">
      <summary>{data.headers.join(' · ')}</summary>
      <ScrollTable>
        <table>
          <thead>
            <tr>
              {[data.key, ...data.headers].map((name) => (
                <th key={name} scope="col">
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.rows.map((row) => (
              <tr key={row[0]}>
                {row.map((cell, i) => (
                  <td key={i}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollTable>
    </details>
  );
}

type Series = NonNullable<ReturnType<typeof distribution>>['data'];

function Bars({ data }: { data: Series }) {
  const max = Math.max(...data.map((item) => Number(item.count)));
  return (
    <dl className="report-bars">
      {data.map(({ label, count, unit }) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>
            <span aria-hidden="true">
              <i style={{ width: (Number(count) / max) * 100 + '%' }} />
            </span>
            <b>
              {count}
              {unit}
            </b>
          </dd>
        </div>
      ))}
    </dl>
  );
}

// Show shares only for a short, complete breakdown of a named total.
// The same values remain printed in the legend while inspecting a slice.
function Breakdown({ data, total }: { data: Series; total: { label: string; value: string } }) {
  const [selected, select] = useState<string>();
  const sum = data.reduce((n, d) => n + Number(d.count), 0);
  const active = data.some((d) => d.label === selected) ? selected : undefined;
  return (
    <div
      className="report-breakdown"
      onKeyDown={(e) => {
        if (e.key === 'Escape') select(undefined);
      }}
    >
      <div className="report-wheel">
        <svg viewBox="0 0 100 100" aria-hidden="true">
          {data.map(({ label, count }, i) => {
            const offset = data.slice(0, i).reduce((n, d) => n + Number(d.count), 0);
            return (
              <circle
                key={label}
                r={43}
                cx={50}
                cy={50}
                pathLength={sum}
                transform="rotate(-90 50 50)"
                strokeDasharray={count + ' ' + (sum - Number(count))}
                strokeDashoffset={-offset}
                data-muted={(active && active !== label) || undefined}
              />
            );
          })}
        </svg>
        <dl>
          <dt>{total.label}</dt>
          <dd>{total.value}</dd>
        </dl>
      </div>
      <div className="report-key">
        {data.map(({ label, count, unit }) => (
          <button
            key={label}
            type="button"
            aria-pressed={active === label}
            onClick={() => select(active === label ? undefined : label)}
          >
            <i aria-hidden="true" />
            <span>{label}</span>
            <b>
              {count}
              {unit}
            </b>
          </button>
        ))}
      </div>
    </div>
  );
}

/** Only a completed, foldable exchange supplies results. Keep every original block
 * available, without re-parsing the message, querying data or changing copy. */
export function AnswerReport({ children }: { children: ReactNode }) {
  const results = useContext(ReportResults);
  const { t } = useTranslation('agent');
  const [original, setOriginal] = useState(false);
  const report = useMemo(() => results && reportBlocks(children), [children, results]);
  const source = useContext(ReportSource);
  if (!results) return children;
  const fallback = (
    <>
      <StoredReport results={results} snapshot={source?.snapshot} />
      <WithoutRepeats drawn={reportTables(results, source?.snapshot)}>{children}</WithoutRepeats>
    </>
  );
  if (!report)
    return source && !reportCoverage(reportNodes(children), results, source.snapshot)
      ? fallback
      : children;
  const { intro, blocks } = report;
  const figures = headline(results);
  const glossary = isGlossary(blocks[0], results) ? blocks[0] : undefined;
  const first = blocks[glossary ? 1 : 0];
  const bars = distribution(first, results, source?.snapshot);
  const overview = new Set(figures.map((figure) => figure.id));
  if (bars) overview.add(bars.id);
  const extras =
    source &&
    reportCoverage(
      blocks.flatMap((block) => block.body),
      results,
      source.snapshot,
      overview,
    );
  if (source && !extras) return fallback;
  const total = bars?.data.reduce((n, item) => n + Number(item.count), 0);
  const breakdown =
    bars && total && bars.data.length <= 4 && bars.data.every((item) => Number(item.count) > 0)
      ? figures.find(
          (f) =>
            f.label === bars.measure &&
            bars.basis !== null &&
            f.basis === bars.basis &&
            f.raw === String(total) &&
            f.label.length <= 10 &&
            f.value.length <= 6,
        )
      : undefined;
  const stats = figures.filter((f) => f !== breakdown);
  return (
    <div className="answer-report">
      <div className="report-toolbar">
        <span>
          <ChartNoAxesCombined aria-hidden size={18} />
          {t('report.title')}
        </span>
        <div className="report-views report-switch" role="group" aria-label={t('report.title')}>
          <button type="button" aria-pressed={!original} onClick={() => setOriginal(false)}>
            <LayoutDashboard size={14} aria-hidden />
            {t('report.visual')}
          </button>
          <button type="button" aria-pressed={original} onClick={() => setOriginal(true)}>
            <FileText size={14} aria-hidden />
            {t('report.original')}
          </button>
        </div>
      </div>
      {original ? (
        <div className="report-source">{children}</div>
      ) : (
        <>
          <div className="report-intro">{intro}</div>
          {(figures.length > 0 || bars) && (
            <div className="report-overview" data-ring={breakdown ? true : undefined}>
              {figures.length > 0 && (
                <div className="report-figures">
                  {figures[0].scope && <div className="report-count-scope">{figures[0].scope}</div>}
                  <dl className="report-counts">
                    {stats.map(({ label, value }, i) => (
                      <div key={i}>
                        <dt>{label}</dt>
                        <dd>{value}</dd>
                      </div>
                    ))}
                  </dl>
                </div>
              )}
              {bars && (
                <div className="report-distribution">
                  <div className="report-subhead">{first.title}</div>
                  {breakdown ? (
                    <Breakdown data={bars.data} total={breakdown} />
                  ) : (
                    <Bars data={bars.data} />
                  )}
                </div>
              )}
            </div>
          )}
          {glossary && (
            <details className="report-glossary" open>
              <summary>
                <BookOpen size={15} aria-hidden />
                {glossary.title}
                <ChevronDown size={15} aria-hidden />
              </summary>
              {glossary.body}
            </details>
          )}
          {blocks.map((block, i) => {
            if (block === glossary || (block === first && bars)) return null;
            return (
              <section className="report-section" key={i}>
                <h3>{block.title}</h3>
                {block.body.map((node, j) => (
                  <Fragment key={j}>
                    <TableBlock node={node} />
                    {extras?.has(node) && <ExtraTable data={extras.get(node)!} />}
                  </Fragment>
                ))}
              </section>
            );
          })}
        </>
      )}
    </div>
  );
}
