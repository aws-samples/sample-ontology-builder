import { type CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import { LINES } from './brand-mesh';
import './thinking-indicator.css';

/** The shared Knoria mark, with light moving along its existing SVG lines. */
export function ThinkingMark({ className = '' }: { className?: string }) {
  return (
    <span className={`thinking-mark ${className}`.trim()} aria-hidden="true">
      <img src="/brand-mark.svg" width="28" height="28" alt="" />
      <svg className="thinking-light" viewBox="0 0 200 200" fill="none">
        <g className="thinking-flow">
          {LINES.map((line) => (
            <line
              key={line.order}
              x1={line.x1}
              y1={line.y1}
              x2={line.x2}
              y2={line.y2}
              pathLength={1}
              style={{ '--order': line.order } as CSSProperties}
            />
          ))}
        </g>
      </svg>
    </span>
  );
}

/** A fixed footprint while work continues; model prose explains the changing context. */
export function ThinkingIndicator({
  label,
  activity,
  detail,
  elapsed,
}: {
  label?: string;
  activity?: string;
  detail?: string;
  elapsed?: string;
}) {
  const { t } = useTranslation('agent');
  return (
    <div className="thinking-indicator" role="status" aria-label={label ?? t('thinkingLabel')}>
      <ThinkingMark />
      <span className="thinking-copy">
        <span className="thinking-label">{activity ?? label ?? t('thinkingLabel')}…</span>
        {detail && (
          <span className="thinking-detail" title={detail}>
            {detail}
          </span>
        )}
      </span>
      <span className="thinking-elapsed" aria-hidden="true">
        {elapsed}
      </span>
    </div>
  );
}
