import { GitCompareArrows, Table2 } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { comparisonRanks } from './comparison-ranks';
import './rank-comparison.css';

type Comparison = NonNullable<ReturnType<typeof comparisonRanks>>;
type Entry = Comparison['entries'][number];

export function RankComparison({
  comparison,
  children,
}: {
  comparison: Comparison;
  children: ReactNode;
}) {
  const { t } = useTranslation('agent');
  const [table, setTable] = useState(false);
  return (
    <div className="rank-comparison">
      <div className="rank-tools">
        <span>
          {comparison.key} · {comparison.tag}
        </span>
        <div className="report-switch" role="group" aria-label={t('report.comparison')}>
          <button type="button" aria-pressed={!table} onClick={() => setTable(false)}>
            <GitCompareArrows aria-hidden size={14} />
            {t('report.lines')}
          </button>
          <button type="button" aria-pressed={table} onClick={() => setTable(true)}>
            <Table2 aria-hidden size={14} />
            {t('report.table')}
          </button>
        </div>
      </div>
      {table ? children : <RankFlow comparison={comparison} />}
    </div>
  );
}

// Endpoints are ordered observations at equal intervals, not a numerical
// axis. The actual ranks (including gaps and ties) are printed on both sides.
function RankFlow({ comparison: { left, right, entries } }: { comparison: Comparison }) {
  const { t } = useTranslation('agent');
  const [pinned, pin] = useState<string>();
  const [hovered, hover] = useState<string>();
  // Scrolling to a keyboard selection may put a different row under a stationary pointer.
  const active = pinned ?? hovered;
  const item = entries.find((row) => row.id === active);
  const a = [...entries].sort((x, y) => x.a - y.a);
  const b = [...entries].sort((x, y) => x.b - y.b);
  const links = [...entries].sort((x, y) => Number(x.id === active) - Number(y.id === active));
  function column(side: 'a' | 'b', rows: Entry[]) {
    return (
      <div className="rank-endpoints" data-side={side}>
        {rows.map((row) => {
          const { id, valueA, valueB } = row;
          return (
            <button
              type="button"
              key={id}
              title={[id, left, valueA, right, valueB].join(' · ')}
              data-active={id === active || undefined}
              aria-pressed={pinned === id}
              aria-label={[
                id,
                left,
                valueA,
                t('report.rank', { rank: row.a }),
                right,
                valueB,
                t('report.rank', { rank: row.b }),
              ].join(', ')}
              onClick={() => {
                hover(undefined);
                pin(pinned === id ? undefined : id);
              }}
              onFocus={(event) => {
                if (event.currentTarget.matches(':focus-visible')) hover(id);
              }}
              onBlur={() => hover(undefined)}
              onPointerEnter={(event) => {
                if (event.pointerType === 'mouse') hover(id);
              }}
              onPointerLeave={() => hover(undefined)}
            >
              <span className="rank-number">{row[side]}</span>
              <span className="rank-label">{id}</span>
              <span className="rank-value">{side === 'a' ? valueA : valueB}</span>
            </button>
          );
        })}
      </div>
    );
  }
  return (
    <div
      className="rank-flow"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          pin(undefined);
          hover(undefined);
        }
      }}
    >
      <div className="rank-axis">
        <b>{left}</b>
        {item && (
          <span className="rank-focus">
            {t('report.rank', { rank: item.a })} <span aria-hidden>→</span>{' '}
            {t('report.rank', { rank: item.b })}
          </span>
        )}
        <b>{right}</b>
      </div>
      <div className="rank-plot">
        {column('a', a)}
        <div className="rank-lines">
          <svg
            aria-hidden="true"
            viewBox={'0 0 100 ' + entries.length * 40}
            preserveAspectRatio="none"
          >
            {links.map((row) => {
              const start = a.indexOf(row) * 40 + 20;
              const end = b.indexOf(row) * 40 + 20;
              return (
                <path
                  key={row.id}
                  data-active={active ? active === row.id : undefined}
                  data-change={row.a === row.b ? 'same' : row.a > row.b ? 'up' : 'down'}
                  d={'M0 ' + start + ' C44 ' + start + ' 56 ' + end + ' 100 ' + end}
                  vectorEffect="non-scaling-stroke"
                />
              );
            })}
          </svg>
        </div>
        {column('b', b)}
      </div>
      <div className="rank-help">
        <span>{t('report.order')}</span>
        <span>{t('report.select')}</span>
      </div>
    </div>
  );
}
