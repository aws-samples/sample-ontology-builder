import * as THREE from 'three';
import type { Stage } from '../../components/diorama/stage';
import type { Diorama, DioramaMode } from './knowledge-diorama';

/** Include the visible containers as well as their contents when fitting a mode. */
export function modelBounds(shape: Diorama, mode: DioramaMode, layer: string | null = null) {
  const box = new THREE.Box3();
  const point = new THREE.Vector3();
  shape.atoms.forEach((_, i) => {
    const p = shape.place(mode, i, layer ?? undefined);
    if (p.alpha < 0.01) return;
    box.expandByPoint(point.set(p.x - p.w / 2, p.y - p.h / 2, p.z - p.d / 2));
    box.expandByPoint(point.set(p.x + p.w / 2, p.y + p.h / 2, p.z + p.d / 2));
  });
  if (mode === 'inventory') {
    for (const cell of shape.cells) {
      const half = cell.size / 2;
      box.expandByPoint(point.set(cell.x - half, 0, cell.z - half));
      box.expandByPoint(point.set(cell.x + half, 0, cell.z + half + 12));
    }
  }
  if (mode === 'concepts' && shape.towers.length) {
    const x0 = Math.min(...shape.towers.map((t) => t.x - t.w)) - 20;
    const x1 = Math.max(...shape.towers.map((t) => t.x + t.w)) + 20;
    const z0 = Math.min(...shape.towers.map((t) => t.z - t.w)) - 20;
    const z1 = Math.max(...shape.towers.map((t) => t.z + t.w)) + 20;
    for (const plate of shape.layers) {
      if (layer && plate.key !== layer) continue;
      box.expandByPoint(point.set(x0, plate.y, z0));
      box.expandByPoint(point.set(x1, plate.y, z1));
    }
  }
  if (mode === 'relations') {
    for (const arc of shape.arcs) {
      const a = shape.place(mode, arc.from),
        b = shape.place(mode, arc.to);
      const distance = Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);
      box.expandByPoint(
        point.set((a.x + b.x) / 2, Math.max(a.y, b.y) + 24 + distance * 0.35, (a.z + b.z) / 2),
      );
    }
  }
  return box;
}

/** Frame the actual geometry inside the viewport, not behind captions or tools. */
export function fitModel(
  stage: Stage,
  shape: Diorama,
  mode: DioramaMode,
  layer: string | null,
  duration: number,
) {
  const box = modelBounds(shape, mode, layer);
  if (box.isEmpty()) stage.look(shape.view(mode, layer ?? undefined), duration);
  else
    stage.fitTo(box, duration, {
      pad: 0.075,
      areas: [{ right: mode === 'concepts' && !layer ? 0.22 : 0 }],
    });
  stage.tween('model-zoom', stage.camera.zoom, 1, duration, (value) => {
    stage.camera.zoom = value;
    stage.camera.updateProjectionMatrix();
  });
}
