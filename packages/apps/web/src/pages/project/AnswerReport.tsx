import { BookOpen, ChevronDown, FileText, LayoutDashboard } from 'lucide-react';
import { createContext, useContext, useMemo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { comparisonRanks, supportedRanks } from './comparison-ranks';
import type { DrawnTable } from './drawn-tables';
import { RankComparison } from './RankComparison';
import { DrawnTables, RepeatedTable, repeatsOf, WithoutRepeats } from './RepeatedTables';
import { ReportTable } from './ReportTable';
import { distribution, headline, isGlossary, plainTable, reportBlocks } from './report-blocks';
import './answer-report.css';

/** The results a reply explains, where a report of them stands above it (AgentExchange).
 * `rich`: each is whole and told without a reservation, so the reply's own lists and ranks
 * may be drawn where they agree with one. */
export type Explained = { results: Question[]; rich: boolean; snapshot?: KnowledgeSnapshot };
export const ExplainedResults = createContext<Explained | null>(null);

/** Two scores with their ranks, where every row of the table is one result's own. */
function ranksOf(node: ReactNode, results: Question[]) {
  const table = plainTable(node);
  const ranks =
    table &&
    table.rows.length >= 2 &&
    table.rows.length <= 12 &&
    table.rows.every((r) => r[0].length <= 18) &&
    comparisonRanks(table.headers, table.rows);
  const checked =
    ranks &&
    supportedRanks(
      ranks,
      results.flatMap((r) => (r.answer ? [r.answer] : [])),
    );
  return checked &&
    checked.entries.every(
      (e) => e.a < 10000 && e.b < 10000 && e.valueA.length <= 12 && e.valueB.length <= 12,
    )
    ? checked
    : null;
}

function ReportNode({
  node,
  results,
  drawn,
}: {
  node: ReactNode;
  results: Question[];
  drawn: DrawnTable[];
}) {
  const table = plainTable(node);
  if (!table) return node;
  const ranks = ranksOf(node, results);
  if (ranks) return <RankComparison comparison={ranks}>{node}</RankComparison>;
  const same = repeatsOf(node, drawn);
  if (same.length) return <RepeatedTable same={same}>{node}</RepeatedTable>;
  return <ReportTable {...table}>{node}</ReportTable>;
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

/**
 * The words of an answer made of several results, under the report those stand in
 * (StoredReport). A table they write again waits folded. Where a short list or two ranks in
 * them are a result's own, they are drawn as bars, a ring or lines, and the words as they
 * were written stay a press away. Nothing is asked or counted again.
 */
export function AnswerReport({ children }: { children: ReactNode }) {
  const explained = useContext(ExplainedResults);
  const drawn = useContext(DrawnTables);
  const { t } = useTranslation('agent');
  const [original, setOriginal] = useState(false);
  const report = useMemo(() => {
    if (!explained?.rich) return null;
    const { results, snapshot } = explained;
    const read = reportBlocks(children);
    if (!read) return null;
    const { intro, blocks } = read;
    const glossary = isGlossary(blocks[0], results) ? blocks[0] : undefined;
    const first = blocks[glossary ? 1 : 0];
    const bars = first ? distribution(first, results, snapshot) : null;
    const seen =
      bars || glossary || blocks.some(({ body }) => body.some((node) => ranksOf(node, results)));
    return seen ? { intro, blocks, glossary, first, bars, figures: headline(results) } : null;
  }, [children, explained]);
  if (!explained) return children;
  const { bars, blocks, figures, first, glossary, intro } = report ?? {};
  const total = bars?.data.reduce((n, item) => n + Number(item.count), 0);
  const breakdown =
    bars && total && bars.data.length <= 4 && bars.data.every((item) => Number(item.count) > 0)
      ? figures?.find(
          (f) =>
            f.label === bars.measure &&
            bars.basis !== null &&
            f.basis === bars.basis &&
            f.raw === String(total) &&
            f.label.length <= 10 &&
            f.value.length <= 6,
        )
      : undefined;
  return (
    <div
      className="answer-report report-explanation"
      role="region"
      aria-label={t('report.explanation')}
    >
      <div className="report-toolbar">
        <span>
          <FileText aria-hidden size={18} />
          {t('report.explanation')}
        </span>
        {report && (
          <div
            className="report-views report-switch"
            role="group"
            aria-label={t('report.explanation')}
          >
            <button type="button" aria-pressed={!original} onClick={() => setOriginal(false)}>
              <LayoutDashboard size={14} aria-hidden />
              {t('report.visual')}
            </button>
            <button type="button" aria-pressed={original} onClick={() => setOriginal(true)}>
              <FileText size={14} aria-hidden />
              {t('report.original')}
            </button>
          </div>
        )}
      </div>
      {!report || original ? (
        <div className="report-source">
          <WithoutRepeats drawn={drawn}>{children}</WithoutRepeats>
        </div>
      ) : (
        <>
          <div className="report-intro">{intro}</div>
          {bars && (
            <div className="report-overview">
              <div className="report-distribution">
                <div className="report-subhead">{first?.title}</div>
                {breakdown ? (
                  <Breakdown data={bars.data} total={breakdown} />
                ) : (
                  <Bars data={bars.data} />
                )}
              </div>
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
          {blocks?.map((block, i) => {
            if (block === glossary || (block === first && bars)) return null;
            return (
              <section className="report-section" key={i}>
                <h3>{block.title}</h3>
                {block.body.map((node, j) => (
                  <ReportNode key={j} node={node} results={explained.results} drawn={drawn} />
                ))}
              </section>
            );
          })}
        </>
      )}
    </div>
  );
}
