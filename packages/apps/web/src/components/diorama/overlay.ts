/** Words over a diorama: HTML labels following points of the scene, each frame. */

export type At = (key: string) => { x: number; y: number } | null;

// A label's size, measured once: read each frame between the writes, it forced a layout
// per label per frame while the scene turned. A label is a new element when its words change.
const sizes = new WeakMap<HTMLElement, { w: number; h: number }>();
function sizeOf(el: HTMLElement) {
  let size = sizes.get(el);
  if (!size) {
    size = { w: el.offsetWidth, h: el.offsetHeight };
    sizes.set(el, size);
  }
  return size;
}

/**
 * Each label put over its anchor (`data-anchor`), as the scene now is. A name
 * (`tower:`) that would cover one placed before it is left out until there is room;
 * stacked labels (`layer:`) stand in a column at the right, each joined to its anchor by
 * a line (`data-leader`).
 */
export function placeLabels(
  layer: HTMLDivElement | null,
  at: At,
  { bounded = false, avoidOverlap = false }: { bounded?: boolean; avoidOverlap?: boolean } = {},
) {
  if (!layer) return;
  const width = layer.clientWidth;
  const height = layer.clientHeight;
  if (bounded) {
    const signature = `${width}:${height}`;
    if (layer.dataset.labelSize !== signature) {
      layer.dataset.labelSize = signature;
      layer.querySelectorAll<HTMLElement>('[data-anchor]').forEach((el) => sizes.delete(el));
    }
  }
  const taken: { x0: number; x1: number; y0: number; y1: number }[] = [];
  const stacked: { el: HTMLElement; key: string; x: number; y: number }[] = [];
  for (const el of layer.querySelectorAll<HTMLElement>('[data-anchor]')) {
    const key = el.dataset.anchor!;
    let p = at(key);
    if (!p || (bounded && (p.x < -24 || p.x > width + 24 || p.y < -24 || p.y > height + 24))) {
      el.style.opacity = '0';
      if (bounded) el.style.visibility = 'hidden';
      continue;
    }
    if (bounded) el.style.visibility = '';
    if (key.startsWith('layer:')) {
      stacked.push({ el, key, x: p.x, y: p.y });
      continue;
    }
    if (key.startsWith('tower:') || avoidOverlap) {
      const { w, h } = sizeOf(el);
      if (bounded)
        p = {
          x: Math.max(w / 2 + 8, Math.min(width - w / 2 - 8, p.x)),
          y: Math.max(h + 8, Math.min(height - 8, p.y)),
        };
      const box = { x0: p.x - w / 2 - 4, x1: p.x + w / 2 + 4, y0: p.y - h - 2, y1: p.y + 2 };
      const covers = taken.some(
        (b) => b.x0 < box.x1 && box.x0 < b.x1 && b.y0 < box.y1 && box.y0 < b.y1,
      );
      if (covers) {
        el.style.opacity = '0';
        if (bounded) el.style.visibility = 'hidden';
        continue;
      }
      taken.push(box);
    }
    if (bounded && key.startsWith('cell:')) {
      const { w, h } = sizeOf(el);
      p = {
        x: Math.max(8, Math.min(width - w - 8, p.x)),
        y: Math.max(8, Math.min(height - h - 8, p.y)),
      };
    }
    el.style.opacity = '';
    el.style.transform = `translate3d(${p.x}px, ${p.y}px, 0)`;
  }
  // The layers' column: top to bottom as the plates are, never closer than a label's height.
  stacked.sort((a, b) => a.y - b.y);
  const column = bounded ? width - Math.min(190, width * 0.42) - 12 : width - 190;
  const step = Math.max(24, ...stacked.map((s) => sizeOf(s.el).h)) + 6;
  const capacity = bounded ? Math.max(0, Math.floor((height - 16) / step)) : stacked.length;
  let floor = bounded ? 8 + step / 2 : -Infinity;
  for (const [index, s] of stacked.entries()) {
    if (index >= capacity) {
      s.el.style.opacity = '0';
      s.el.style.visibility = 'hidden';
      const leader = layer.querySelector<SVGPathElement>(`[data-leader="${s.key}"]`);
      leader?.setAttribute('d', '');
      continue;
    }
    const ceiling = height - 8 - step / 2 - (Math.min(capacity, stacked.length) - index - 1) * step;
    const y = Math.max(bounded ? Math.min(s.y, ceiling) : s.y, floor);
    floor = y + (bounded ? step : Math.max(sizeOf(s.el).h, 22) + 8);
    if (bounded) s.el.style.visibility = '';
    s.el.style.opacity = '';
    s.el.style.transform = `translate3d(${column}px, ${y}px, 0)`;
    const line = layer.querySelector<SVGPathElement>(`[data-leader="${s.key}"]`);
    if (line) {
      const bend = column - 28;
      line.setAttribute('d', `M ${s.x} ${s.y} L ${bend} ${y} L ${column - 6} ${y}`);
    }
  }
}
