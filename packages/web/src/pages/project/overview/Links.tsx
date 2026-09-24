import { useLayoutEffect, useState, type RefObject } from 'react';

export type Link = { from: string; to: string; lit: boolean };

/**
 * Curves from each source card to the concepts it feeds, drawn over the canvas between
 * the two columns. Positions are read from the cards themselves, again on every resize.
 */
export function Links({
  container,
  from,
  to,
  links,
}: {
  container: RefObject<HTMLElement | null>;
  from: Map<string, HTMLElement>;
  to: Map<string, HTMLElement>;
  links: Link[];
}) {
  const [paths, setPaths] = useState<{ d: string; lit: boolean; key: string }[]>([]);
  const [size, setSize] = useState({ width: 0, height: 0 });

  useLayoutEffect(() => {
    const box = container.current;
    if (!box) return;
    const measure = () => {
      const origin = box.getBoundingClientRect();
      setSize({ width: origin.width, height: origin.height });
      setPaths(
        links.flatMap((link) => {
          const a = from.get(link.from)?.getBoundingClientRect();
          const b = to.get(link.to)?.getBoundingClientRect();
          if (!a || !b) return [];
          const x1 = a.right - origin.left;
          const y1 = a.top + Math.min(a.height / 2, 28) - origin.top;
          const x2 = b.left - origin.left;
          const y2 = b.top + b.height / 2 - origin.top;
          const bend = (x2 - x1) * 0.55;
          return [
            {
              key: `${link.from}>${link.to}`,
              lit: link.lit,
              d: `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`,
            },
          ];
        }),
      );
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    for (const element of [...from.values(), ...to.values()]) observer.observe(element);
    return () => observer.disconnect();
  }, [container, from, to, links]);

  return (
    <svg className="overview-links" width={size.width} height={size.height} aria-hidden="true">
      {paths.map((p) => (
        <path key={p.key} d={p.d} className={p.lit ? 'lit' : undefined} />
      ))}
      {paths.map((p) => {
        const [x, y] = p.d.split(' ').slice(1, 3).map(Number);
        return <circle key={`${p.key}:dot`} cx={x} cy={y} r={2.2} />;
      })}
    </svg>
  );
}
