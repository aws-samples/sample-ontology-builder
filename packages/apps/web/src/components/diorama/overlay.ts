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
export function placeLabels(layer: HTMLDivElement | null, at: At) {
  if (!layer) return;
  const width = layer.clientWidth;
  const taken: { x0: number; x1: number; y0: number; y1: number }[] = [];
  const stacked: { el: HTMLElement; key: string; x: number; y: number }[] = [];
  for (const el of layer.querySelectorAll<HTMLElement>('[data-anchor]')) {
    const key = el.dataset.anchor!;
    const p = at(key);
    if (!p) {
      el.style.opacity = '0';
      continue;
    }
    if (key.startsWith('layer:')) {
      stacked.push({ el, key, x: p.x, y: p.y });
      continue;
    }
    if (key.startsWith('tower:')) {
      const { w, h } = sizeOf(el);
      const box = { x0: p.x - w / 2 - 4, x1: p.x + w / 2 + 4, y0: p.y - h - 2, y1: p.y + 2 };
      const covers = taken.some(
        (b) => b.x0 < box.x1 && box.x0 < b.x1 && b.y0 < box.y1 && box.y0 < b.y1,
      );
      if (covers) {
        el.style.opacity = '0';
        continue;
      }
      taken.push(box);
    }
    el.style.opacity = '';
    el.style.transform = `translate3d(${p.x}px, ${p.y}px, 0)`;
  }
  // The layers' column: top to bottom as the plates are, never closer than a label's height.
  stacked.sort((a, b) => a.y - b.y);
  const column = width - 190;
  let floor = -Infinity;
  for (const s of stacked) {
    const y = Math.max(s.y, floor);
    floor = y + Math.max(sizeOf(s.el).h, 22) + 8;
    s.el.style.opacity = '';
    s.el.style.transform = `translate3d(${column}px, ${y}px, 0)`;
    const line = layer.querySelector<SVGPathElement>(`[data-leader="${s.key}"]`);
    if (line) {
      const bend = column - 28;
      line.setAttribute('d', `M ${s.x} ${s.y} L ${bend} ${y} L ${column - 6} ${y}`);
    }
  }
}
