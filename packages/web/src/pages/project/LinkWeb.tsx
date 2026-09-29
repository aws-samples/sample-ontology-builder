import { motion } from 'motion/react';
import type { ReactNode } from 'react';
import { spring } from '../../components/motion';

const ROW = 52;
const GAP = 6;
const HUB_X = 30;
const CARD_X = 132;

export type Linked = { key: string; rgb: string; content: ReactNode };

/**
 * One thing and what it reaches, drawn as light: the hub on the left, each item a card on
 * the right, joined by a curve that glows in the item's hue with beads of light flowing
 * along it. The items are a list read as a list; the curves are decoration.
 */
export function LinkWeb({ hub, items, label }: { hub: string; items: Linked[]; label: string }) {
  const height = Math.max(items.length * (ROW + GAP) - GAP, ROW);
  const hubY = height / 2;
  const curve = (i: number) => {
    const y = i * (ROW + GAP) + ROW / 2;
    const bend = (CARD_X - HUB_X) * 0.55;
    return `M ${HUB_X} ${hubY} C ${HUB_X + bend} ${hubY}, ${CARD_X - bend} ${y}, ${CARD_X - 4} ${y}`;
  };
  return (
    <div className="link-web" style={{ height }}>
      <svg className="link-web-lines" width={CARD_X} height={height} aria-hidden="true">
        <defs>
          {items.map((item) => (
            <linearGradient key={item.key} id={`lw-${item.key}`} x1="0" x2="1">
              <stop offset="0" stopColor="rgb(87 196 216)" stopOpacity="0.7" />
              <stop offset="1" stopColor={`rgb(${item.rgb})`} stopOpacity="0.9" />
            </linearGradient>
          ))}
        </defs>
        {items.map((item, i) => (
          <g key={item.key}>
            <path d={curve(i)} className="link-web-glow" stroke={`rgb(${item.rgb} / 0.35)`} />
            <motion.path
              d={curve(i)}
              className="link-web-line"
              stroke={`url(#lw-${item.key})`}
              initial={{ pathLength: 0 }}
              animate={{ pathLength: 1 }}
              transition={{ ...spring.gentle, delay: 0.05 * i }}
            />
          </g>
        ))}
      </svg>
      {items.map((item, i) => (
        <span
          key={item.key}
          className="link-web-bead"
          aria-hidden="true"
          style={{
            offsetPath: `path('${curve(i)}')`,
            animationDelay: `${-i * 0.7}s`,
            background: `rgb(${item.rgb})`,
            boxShadow: `0 0 10px 2px rgb(${item.rgb} / 70%)`,
          }}
        />
      ))}
      <span className="link-web-hub" style={{ top: hubY }} aria-hidden="true">
        <span />
        <small>{hub}</small>
      </span>
      <ul className="link-web-items" aria-label={label} style={{ left: CARD_X }}>
        {items.map((item, i) => (
          <motion.li
            key={item.key}
            style={{ height: ROW }}
            initial={{ opacity: 0, x: 12 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ ...spring.gentle, delay: 0.06 * i }}
          >
            {item.content}
          </motion.li>
        ))}
      </ul>
    </div>
  );
}
