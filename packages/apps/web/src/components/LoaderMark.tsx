import { useId } from 'react';
import { LINES, MESH, NODES } from './brand-mesh';
import './loader-mark.css';

/**
 * The brand mark, small, beside words that say something is under way: the mark rests
 * dim while a light runs along its links from the middle outward, each node glinting as
 * the light reaches it, again and again. Less motion: the mark, still. For the eye only;
 * what is under way is said in the words beside it.
 */
export function LoaderMark({ className }: { className?: string }) {
  // Its own gradient, whatever the id React gives is made of.
  const depth = `loader-mark-${useId().replace(/[^\w-]/g, '')}`;
  return (
    <svg
      className={className ? `loader-mark ${className}` : 'loader-mark'}
      viewBox="0 0 200 200"
      fill="none"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={depth} x1="125" y1="25" x2="78" y2="181" gradientUnits="userSpaceOnUse">
          <stop stopColor="var(--mark-1)" />
          <stop offset=".48" stopColor="var(--mark-2)" />
          <stop offset="1" stopColor="var(--mark-3)" />
        </linearGradient>
      </defs>
      <g strokeLinecap="round" strokeLinejoin="round" strokeWidth="11">
        <path className="loader-mark-rest" d={MESH} stroke={`url(#${depth})`} />
        <g className="loader-mark-light">
          {LINES.map((l) => (
            <line
              key={l.order}
              x1={l.x1}
              y1={l.y1}
              x2={l.x2}
              y2={l.y2}
              pathLength={1}
              style={{ ['--i' as string]: l.order }}
            />
          ))}
        </g>
      </g>
      <g className="loader-mark-nodes">
        {NODES.map((n, i) => (
          <circle key={i} cx={n.x} cy={n.y} r="10" style={{ ['--i' as string]: n.order }} />
        ))}
      </g>
    </svg>
  );
}
