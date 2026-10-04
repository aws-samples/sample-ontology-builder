import { motion } from 'motion/react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import * as THREE from 'three';
import { Atoms } from '../../components/diorama/atoms';
import { Stage } from '../../components/diorama/stage';
import { prefersReducedMotion, spring } from '../../components/motion';
import i18n from '../../i18n';
import {
  tableTitle,
  type ConceptKnowledge,
  type JoinKnowledge,
  type MetricKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { diorama, MODES, TONE, type Diorama, type DioramaMode } from './knowledge-diorama';
import './diorama.css';

type Label = {
  key: string;
  kind: 'tower' | 'layer' | 'cell';
  title: string;
  count?: number;
  sub?: string;
};

/**
 * The knowledge as a model a reader turns over (knowledge-diorama.ts): the same pieces
 * flown between four arrangements. A press on a table opens it on the right, as the map's
 * does.
 */
export default function KnowledgeDiorama({
  tables,
  joins,
  metrics,
  concepts,
  waiting,
  onTable,
}: {
  tables: TableKnowledge[];
  joins: JoinKnowledge[];
  metrics: MetricKnowledge[];
  concepts: ConceptKnowledge[];
  waiting: { concepts: number; proposals: number };
  onTable: (id: string) => void;
}) {
  const { t } = useTranslation('concepts');
  const host = useRef<HTMLDivElement>(null);
  const overlay = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<DioramaMode>('model');
  const shape = useMemo(
    () => diorama(tables, joins, metrics, concepts, waiting),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- its two numbers, not the object
    [tables, joins, metrics, concepts, waiting.concepts, waiting.proposals],
  );
  const scene = useRef<{ stage: Stage; atoms: Atoms; extras: Extras; mode: DioramaMode } | null>(
    null,
  );

  useEffect(() => {
    if (!host.current) return;
    const still = prefersReducedMotion();
    const stage = new Stage(host.current, { still });
    const atoms = new Atoms(shape.atoms.length, TONE.edge);
    stage.scene.add(atoms.group);
    atoms.set((i) => {
      // Assembled from below, each piece rising into its tower.
      const p = shape.place('model', i);
      return still ? p : { ...p, y: p.y - 60, alpha: 0 };
    });
    atoms.outline(() => ({ color: TONE.edge, alpha: 0.3 }));
    const extras = buildExtras(stage, shape);
    atoms.fly((i) => shape.place('model', i), {
      duration: still ? 0 : 1600,
      stagger: 0.6,
      arc: 0,
      order: (i) => shape.place('model', i).y / 120,
    });
    stage.move((at) => atoms.update(at));
    stage.look(shape.view('model'), 0);
    for (const tower of shape.towers) {
      stage.anchor(
        `tower:${tower.table.id}`,
        () => new THREE.Vector3(tower.x, tower.top + 6, tower.z),
      );
    }
    shape.layers.forEach((layer) => {
      stage.anchor(`layer:${layer.key}`, () =>
        scene.current?.mode === 'concepts' ? extras.layerCorner(layer.key) : null,
      );
    });
    for (const cell of shape.cells) {
      stage.anchor(`cell:${cell.kind}`, () =>
        scene.current?.mode === 'inventory'
          ? new THREE.Vector3(cell.x - cell.size / 2, 0, cell.z + cell.size / 2 + 8)
          : null,
      );
    }
    const stop = stage.onFrame((at) => place(overlay.current, at));
    scene.current = { stage, atoms, extras, mode: 'model' };
    return () => {
      stop();
      atoms.dispose();
      stage.dispose();
      scene.current = null;
    };
  }, [shape]);

  const choose = (next: DioramaMode) => {
    const s = scene.current;
    if (!s || next === s.mode) return;
    const flight = shape.flight(s.mode, next);
    const duration = s.stage.still ? 0 : flight.duration;
    s.atoms.fly((i) => shape.place(next, i), { ...flight, duration });
    s.atoms.outline((i) =>
      next === 'relations' && shape.keyed[i]
        ? { color: TONE.link, alpha: 0.9 }
        : next === 'relations'
          ? { color: TONE.edge, alpha: 0.12 }
          : { color: TONE.edge, alpha: 0.3 },
    );
    s.stage.move((at) => s.atoms.update(at));
    s.extras.show(next, s.stage.still ? 0 : 700);
    s.stage.look(shape.view(next), s.stage.still ? 0 : 1300);
    s.mode = next;
    setMode(next);
  };

  const press = (event: React.MouseEvent) => {
    const s = scene.current;
    if (!s) return;
    const points =
      mode === 'model' || mode === 'relations'
        ? shape.towers.map((tower) => ({
            key: tower.table.id,
            at: new THREE.Vector3(tower.x, tower.top / 2, tower.z),
          }))
        : shape.atoms.flatMap((a, i) =>
            s.atoms.shown(i) ? [{ key: a.table.id, at: s.atoms.centre(i) }] : [],
          );
    const picked = s.stage.pick(event.clientX, event.clientY, points);
    if (picked) onTable(picked);
  };

  const labels = labelsOf(shape, mode);
  const linked = shape.arcs.length;
  const toCheck = shape.checks.reduce((n, c) => n + c.count, 0);

  return (
    <div className="diorama" data-mode={mode}>
      <div ref={host} className="diorama-stage" onClick={press} aria-hidden="true" />
      <div ref={overlay} className="diorama-overlay" aria-hidden="true">
        <svg className="diorama-leaders">
          {labels
            .filter((label) => label.kind === 'layer')
            .map((label) => (
              <path key={label.key} data-leader={label.key} />
            ))}
        </svg>
        {labels.map((label) => (
          <span
            key={label.key}
            className={`diorama-label diorama-label-${label.kind}`}
            data-anchor={label.key}
          >
            {label.count !== undefined && <b>{label.count.toLocaleString()}</b>}
            <span>{label.title}</span>
            {label.sub && <small>{label.sub}</small>}
          </span>
        ))}
      </div>
      <nav className="diorama-modes" aria-label={t('diorama.modes')}>
        {MODES.map((m, n) => (
          <button key={m} type="button" aria-pressed={mode === m} onClick={() => choose(m)}>
            {mode === m && (
              <motion.span
                layoutId="diorama-mode"
                className="diorama-mode-lit"
                transition={spring.snappy}
              />
            )}
            <small>{String(n + 1).padStart(2, '0')}</small>
            {t(`diorama.mode.${m}`)}
          </button>
        ))}
      </nav>
      <motion.header
        key={mode}
        className="diorama-caption"
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={spring.gentle}
      >
        <p className="diorama-eyebrow">{t(`diorama.eyebrow.${mode}`)}</p>
        <p>{t(`diorama.caption.${mode}`)}</p>
        {mode === 'relations' && (
          <dl className="diorama-counts">
            <div>
              <dt>{t('diorama.joins')}</dt>
              <dd>{linked.toLocaleString()}</dd>
            </div>
            <div data-tone="warning">
              <dt>{t('diorama.toCheck')}</dt>
              <dd>{toCheck.toLocaleString()}</dd>
            </div>
          </dl>
        )}
      </motion.header>
      {mode === 'relations' && (
        <motion.aside
          className="diorama-card"
          initial={{ opacity: 0, x: 12 }}
          animate={{ opacity: 1, x: 0 }}
          transition={spring.panel}
        >
          <p className="diorama-eyebrow">{t('diorama.checks')}</p>
          <ul>
            {shape.checks.map((c) => (
              <li key={c.kind} data-zero={c.count === 0 || undefined}>
                <span>{t(`diorama.check.${c.kind}`)}</span>
                <b>{c.count}</b>
              </li>
            ))}
          </ul>
        </motion.aside>
      )}
      {mode === 'inventory' && (
        <motion.aside
          className="diorama-card"
          initial={{ opacity: 0, x: 12 }}
          animate={{ opacity: 1, x: 0 }}
          transition={spring.panel}
        >
          <p className="diorama-eyebrow">{t('diorama.inventory')}</p>
          <p className="diorama-total">{shape.atoms.length.toLocaleString()}</p>
          <p>{t('diorama.pieces', { tables: shape.towers.length, metrics: metrics.length })}</p>
        </motion.aside>
      )}
    </div>
  );
}

type At = (key: string) => { x: number; y: number } | null;

/**
 * Each label put over its anchor, as the scene now is. A table's name that would cover
 * one placed before it (a bigger table's) is left out until there is room; the layers'
 * counts stand in a column at the right, each joined to its plate by a line.
 */
function place(layer: HTMLDivElement | null, at: At) {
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
      const w = el.offsetWidth;
      const h = el.offsetHeight;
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
    floor = y + Math.max(s.el.offsetHeight, 22) + 8;
    s.el.style.opacity = '';
    s.el.style.transform = `translate3d(${column}px, ${y}px, 0)`;
    const line = layer.querySelector<SVGPathElement>(`[data-leader="${s.key}"]`);
    if (line) {
      const bend = column - 28;
      line.setAttribute('d', `M ${s.x} ${s.y} L ${bend} ${y} L ${column - 6} ${y}`);
    }
  }
}

function labelsOf(shape: Diorama, mode: DioramaMode): Label[] {
  if (mode === 'model') {
    return [...shape.towers]
      .sort((a, b) => (b.table.rows ?? 0) - (a.table.rows ?? 0))
      .slice(0, 28)
      .map((tower) => ({
        key: `tower:${tower.table.id}`,
        kind: 'tower',
        title: tableTitle(tower.table),
      }));
  }
  if (mode === 'concepts') {
    return shape.layers.map((layer) => ({
      key: `layer:${layer.key}`,
      kind: 'layer',
      title: layer.label,
      count: layer.atoms,
      sub: `· ${i18n.t('concepts:diorama.layerTables', { count: layer.tables })}`,
    }));
  }
  if (mode === 'inventory') {
    return shape.cells.map((cell) => ({
      key: `cell:${cell.kind}`,
      kind: 'cell',
      title:
        cell.kind === 'metric'
          ? i18n.t('concepts:diorama.metrics')
          : i18n.t(`knowledge:columnRole.${cell.kind}`),
      count: cell.count,
    }));
  }
  return [];
}

type Extras = {
  show: (mode: DioramaMode, ms: number) => void;
  layerCorner: (key: string) => THREE.Vector3 | null;
};

/** The arcs, the concept layers' plates and the inventory's cells, each faded in its mode. */
function buildExtras(stage: Stage, shape: Diorama): Extras {
  const fades: { mode: DioramaMode; materials: THREE.Material[]; peak: number[] }[] = [];
  const add = (mode: DioramaMode, objects: THREE.Object3D[]) => {
    const materials: THREE.Material[] = [];
    for (const o of objects) {
      stage.scene.add(o);
      o.traverse((x) => {
        const m = (x as THREE.Mesh).material as THREE.Material | undefined;
        if (m) materials.push(m);
      });
    }
    const peak = materials.map((m) => m.opacity);
    materials.forEach((m) => {
      m.transparent = true;
      m.opacity = 0;
      m.depthWrite = false;
    });
    fades.push({ mode, materials, peak });
  };

  // Relations: each join an arc from the column it reads to the key it reaches.
  const centre = (i: number) => {
    const p = shape.place('relations', i);
    return new THREE.Vector3(p.x, p.y, p.z);
  };
  const arcs = shape.arcs.map((arc) => {
    const a = centre(arc.from);
    const b = centre(arc.to);
    const mid = a.clone().add(b).multiplyScalar(0.5);
    mid.y = Math.max(a.y, b.y) + 24 + a.distanceTo(b) * 0.35;
    const curve = new THREE.QuadraticBezierCurve3(a, mid, b);
    const line = new THREE.Line(
      new THREE.BufferGeometry().setFromPoints(curve.getPoints(40)),
      new THREE.LineBasicMaterial({ color: arc.weak ? TONE.weak : TONE.link, opacity: 0.9 }),
    );
    line.renderOrder = 3;
    return line;
  });
  add('relations', arcs);

  // Concepts: a plate for each layer.
  const towers = shape.towers;
  const xs = towers.flatMap((t) => [t.x - t.w, t.x + t.w]);
  const zs = towers.flatMap((t) => [t.z - t.w, t.z + t.w]);
  const [x0, x1, z0, z1] = xs.length
    ? [Math.min(...xs) - 20, Math.max(...xs) + 20, Math.min(...zs) - 20, Math.max(...zs) + 20]
    : [-50, 50, -50, 50];
  const corners = new Map<string, THREE.Vector3>();
  const plates = shape.layers.flatMap((layer) => {
    const plate = new THREE.Mesh(
      new THREE.PlaneGeometry(x1 - x0, z1 - z0),
      new THREE.MeshBasicMaterial({ color: layer.color, opacity: 0.07, side: THREE.DoubleSide }),
    );
    plate.rotation.x = -Math.PI / 2;
    plate.position.set((x0 + x1) / 2, layer.y - 1.4, (z0 + z1) / 2);
    const rim = new THREE.LineLoop(
      new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(x0, layer.y - 1.4, z0),
        new THREE.Vector3(x1, layer.y - 1.4, z0),
        new THREE.Vector3(x1, layer.y - 1.4, z1),
        new THREE.Vector3(x0, layer.y - 1.4, z1),
      ]),
      new THREE.LineBasicMaterial({ color: layer.color, opacity: 0.55 }),
    );
    corners.set(layer.key, new THREE.Vector3(x1, layer.y - 1.4, z1));
    return [plate, rim];
  });
  add('concepts', plates);

  // Inventory: the cells' outlines.
  const cells = shape.cells.map((cell) => {
    const h = cell.size / 2;
    return new THREE.LineLoop(
      new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(cell.x - h, 0, cell.z - h),
        new THREE.Vector3(cell.x + h, 0, cell.z - h),
        new THREE.Vector3(cell.x + h, 0, cell.z + h),
        new THREE.Vector3(cell.x - h, 0, cell.z + h),
      ]),
      new THREE.LineBasicMaterial({ color: TONE.edge, opacity: 0.35 }),
    );
  });
  add('inventory', cells);

  // The ground the model stands on.
  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(x1 - x0 + 40, z1 - z0 + 40),
    new THREE.MeshBasicMaterial({ color: TONE.ground, opacity: 0.85 }),
  );
  ground.rotation.x = -Math.PI / 2;
  ground.position.set((x0 + x1) / 2, -0.6, (z0 + z1) / 2);
  add('model', [ground]);
  const groundFade = fades[fades.length - 1];
  groundFade.materials.forEach((m, n) => (m.opacity = groundFade.peak[n]));

  let now: DioramaMode = 'model';
  return {
    show(mode, ms) {
      for (const f of fades) {
        const on = f.mode === mode || (f.mode === 'model' && mode === 'relations');
        const was = f.mode === now || (f.mode === 'model' && now === 'relations');
        if (on === was) continue;
        stage.tween(`fade:${f.mode}`, on ? 0 : 1, on ? 1 : 0, ms, (v) =>
          f.materials.forEach((m, n) => (m.opacity = f.peak[n] * v)),
        );
      }
      now = mode;
    },
    layerCorner: (key) => corners.get(key) ?? null,
  };
}
