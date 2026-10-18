import type { CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import { runProgress, type AnalysisRun } from '../../lib/analyses';
import './knowledge-loading.css';

const NODES = [
  [200, 140],
  [116, 92],
  [280, 74],
  [300, 185],
  [147, 219],
  [51, 146],
  [75, 42],
  [190, 35],
  [353, 116],
  [252, 257],
  [64, 236],
];
const EDGES = [
  [0, 1],
  [0, 2],
  [0, 3],
  [0, 4],
  [1, 5],
  [1, 6],
  [1, 7],
  [2, 7],
  [2, 8],
  [3, 8],
  [3, 9],
  [4, 9],
  [4, 10],
  [5, 10],
];

/** The illustration both states share: a small graph whose links form and nodes glow. */
function KnowledgeSketch() {
  return (
    <svg viewBox="0 0 400 290" aria-hidden="true" focusable="false">
      {EDGES.map(([from, to], i) => (
        <line
          key={`${from}-${to}`}
          x1={NODES[from][0]}
          y1={NODES[from][1]}
          x2={NODES[to][0]}
          y2={NODES[to][1]}
          pathLength={1}
          style={{ '--delay': `${i * 0.16}s` } as CSSProperties}
        />
      ))}
      {NODES.map(([cx, cy], i) => (
        <g
          key={i}
          className={i === 0 ? 'knowledge-loading-center' : undefined}
          style={{ '--delay': `${i * 0.22}s` } as CSSProperties}
        >
          <circle className="knowledge-loading-halo" cx={cx} cy={cy} r={i === 0 ? 26 : 15} />
          <circle className="knowledge-loading-node" cx={cx} cy={cy} r={i === 0 ? 10 : 5} />
        </g>
      ))}
    </svg>
  );
}

/** An illustrative loading state; only the status text reports actual analysis progress. */
export function KnowledgeLoading({ running }: { running?: AnalysisRun }) {
  const { t } = useTranslation(['concepts', 'sources']);
  return (
    <div className="knowledge-loading">
      <KnowledgeSketch />
      <div className="knowledge-loading-copy" role="status">
        <h3>{t(running ? 'view.building' : 'view.loading')}</h3>
        {running && (
          <>
            <p>{t('view.buildingNote')}</p>
            <span className="knowledge-loading-stage">
              <span className="activity-dot" aria-hidden="true" />
              {t('sources:status.running', { progress: runProgress(running) })}
            </span>
          </>
        )}
      </div>
    </div>
  );
}

/** No knowledge to draw yet, nothing running: the same sketch, faint and slow, waiting. */
export function KnowledgeWaiting({ note }: { note: string }) {
  const { t } = useTranslation('concepts');
  return (
    <div className="knowledge-loading is-waiting">
      <KnowledgeSketch />
      <div className="knowledge-loading-copy">
        <h3>{t('view.emptyTitle')}</h3>
        <p>{note}</p>
      </div>
    </div>
  );
}
