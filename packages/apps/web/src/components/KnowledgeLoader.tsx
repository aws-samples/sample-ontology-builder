import { LINES, NODES } from './brand-mesh';
import './knowledge-loader.css';

/**
 * Something is being read: the mark's mesh drawing itself line by line from its middle,
 * each node lighting as a line reaches it, again and again. Said as a status, in words.
 */
export function KnowledgeLoader({ label }: { label: string }) {
  return (
    <div className="knowledge-loader" role="status">
      <svg viewBox="0 0 200 200" aria-hidden="true">
        <defs>
          <linearGradient
            id="knowledge-loader-light"
            x1="125"
            y1="25"
            x2="78"
            y2="181"
            gradientUnits="userSpaceOnUse"
          >
            <stop stopColor="var(--mark-1)" />
            <stop offset=".48" stopColor="var(--mark-2)" />
            <stop offset="1" stopColor="var(--mark-3)" />
          </linearGradient>
        </defs>
        <g stroke="url(#knowledge-loader-light)" strokeWidth="3.6" strokeLinecap="round">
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
        {NODES.map((n, i) => (
          <circle key={i} cx={n.x} cy={n.y} r="3.4" style={{ ['--i' as string]: n.order }} />
        ))}
      </svg>
      <span>{label}</span>
    </div>
  );
}
