import { useId } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import { LINES, MESH, NODES } from './brand-mesh';

const EASE = [0.22, 1, 0.36, 1] as const;
const CYCLE = 2.6;

/**
 * The brand mark, which can be drawing: while the page it heads is read, its mesh draws
 * itself from the middle again and again; once read, each line finishes where it is and
 * the mark settles, in the same place, as the page comes in around it.
 */
export function KnowledgeMark({ drawing, className }: { drawing: boolean; className?: string }) {
  const still = useReducedMotion() ?? false;
  const loop = drawing && !still;
  // Its own gradient: a mark in a hidden sidebar would leave a shared one unpainted.
  const depth = `knowledge-mark-depth-${useId().replace(/:/g, '')}`;
  return (
    <svg
      className={className}
      viewBox="0 0 200 200"
      fill="none"
      aria-hidden="true"
      data-drawing={drawing || undefined}
    >
      <defs>
        <linearGradient id={depth} x1="125" y1="25" x2="78" y2="181" gradientUnits="userSpaceOnUse">
          <stop stopColor="var(--mark-1)" />
          <stop offset=".48" stopColor="var(--mark-2)" />
          <stop offset="1" stopColor="var(--mark-3)" />
        </linearGradient>
      </defs>
      <g strokeLinecap="round" strokeLinejoin="round">
        {/* The mark's shallow lower edge, there once it has settled. */}
        <motion.path
          d={MESH}
          transform="translate(0 2.2)"
          stroke="var(--mark-edge)"
          strokeWidth={4.2}
          initial={false}
          animate={{ opacity: drawing ? 0 : 0.65 }}
          transition={{ duration: 0.5, delay: drawing ? 0 : 0.25 }}
        />
        <g stroke={`url(#${depth})`} strokeWidth={4}>
          {LINES.map((l) => (
            <motion.line
              key={l.order}
              x1={l.x1}
              y1={l.y1}
              x2={l.x2}
              y2={l.y2}
              initial={loop ? { pathLength: 0, opacity: 0.3 } : false}
              animate={
                loop
                  ? { pathLength: [0, 1, 1, 1], opacity: [0.3, 1, 1, 0.12] }
                  : { pathLength: 1, opacity: 1 }
              }
              transition={
                loop
                  ? {
                      duration: CYCLE,
                      times: [0, 0.4, 0.78, 1],
                      ease: EASE,
                      repeat: Infinity,
                      delay: l.order * 0.045,
                    }
                  : { duration: still ? 0 : 0.45, ease: EASE, delay: still ? 0 : l.order * 0.012 }
              }
            />
          ))}
        </g>
      </g>
      {NODES.map((n, i) => (
        <motion.circle
          key={i}
          cx={n.x}
          cy={n.y}
          r={3.4}
          fill="var(--mark-core)"
          initial={{ opacity: 0 }}
          animate={loop ? { opacity: [0, 0.95, 0.6, 0] } : { opacity: 0 }}
          transition={
            loop
              ? {
                  duration: CYCLE,
                  times: [0, 0.35, 0.78, 1],
                  repeat: Infinity,
                  delay: 0.24 + n.order * 0.045,
                }
              : { duration: 0.3 }
          }
        />
      ))}
    </svg>
  );
}
