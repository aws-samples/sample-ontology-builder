import { motion } from 'motion/react';
import { ArrowLeft } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import * as THREE from 'three';
import { Atoms } from '../../components/diorama/atoms';
import { placeLabels } from '../../components/diorama/overlay';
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
  onReady,
}: {
  tables: TableKnowledge[];
  joins: JoinKnowledge[];
  metrics: MetricKnowledge[];
  concepts: ConceptKnowledge[];
  waiting: { concepts: number; proposals: number };
  onTable: (id: string) => void;
  /** Called after the initial arrangement has finished and its frame has been drawn. */
  onReady?: () => void;
}) {
  const { t } = useTranslation('concepts');
  const host = useRef<HTMLDivElement>(null);
  const overlay = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<DioramaMode>('model');
  const [layerKey, setLayerKey] = useState<string | null>(null);
  const pointerStart = useRef<{ x: number; y: number } | null>(null);
  const shape = useMemo(
    () => diorama(tables, joins, metrics, concepts, waiting),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- its two numbers, not the object
    [tables, joins, metrics, concepts, waiting.concepts, waiting.proposals],
  );
  const scene = useRef<{
    stage: Stage;
    atoms: Atoms;
    extras: Extras;
    mode: DioramaMode;
    layer: string | null;
  } | null>(null);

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
    let assembled = false;
    let notified = false;
    stage.move((at) => {
      const moving = atoms.update(at);
      assembled = !moving;
      return moving;
    });
    stage.look(shape.view('model'), 0);
    for (const tower of shape.towers) {
      stage.anchor(`tower:${tower.table.id}`, () => {
        const layer = shape.layers.find((l) => l.key === scene.current?.layer);
        return new THREE.Vector3(tower.x, layer ? layer.y + 6 : tower.top + 6, tower.z);
      });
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
    const stop = stage.onFrame((at) => {
      placeLabels(overlay.current, at);
      if (assembled && !notified) {
        notified = true;
        onReady?.();
      }
    });
    scene.current = { stage, atoms, extras, mode: 'model', layer: null };
    return () => {
      stop();
      atoms.dispose();
      stage.dispose();
      scene.current = null;
    };
  }, [shape, onReady]);

  const focusLayer = useCallback(
    (key: string | null) => {
      const s = scene.current;
      if (!s || s.mode !== 'concepts') return;
      if (key !== null && !shape.layers.some((layer) => layer.key === key)) return;
      const previous = s.layer;
      s.layer = key;
      s.atoms.fly((i) => shape.place('concepts', i, key ?? undefined), {
        duration: s.stage.still ? 0 : 650,
        stagger: 0,
        arc: 0,
      });
      s.stage.move((at) => s.atoms.update(at));
      s.extras.focusLayer(key);
      s.stage.look(shape.view('concepts', key ?? undefined), s.stage.still ? 0 : 650);
      setLayerKey(key);
      requestAnimationFrame(() => {
        const root = host.current?.parentElement;
        const target =
          key === null
            ? [...(root?.querySelectorAll<HTMLButtonElement>('.diorama-label-layer') ?? [])].find(
                (button) => button.dataset.anchor === `layer:${previous}`,
              )
            : root?.querySelector<HTMLButtonElement>('.diorama-layer-back');
        target?.focus({ preventScroll: true });
      });
    },
    [shape],
  );

  useEffect(() => {
    if (mode !== 'concepts' || layerKey === null) return;
    const root = host.current?.parentElement;
    const dialog = root?.closest('dialog');
    const cancel = (event: Event) => {
      if (event.target !== dialog || scene.current?.layer == null) return;
      event.preventDefault();
      event.stopPropagation();
      focusLayer(null);
    };
    const keydown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.isComposing || scene.current?.layer == null) return;
      event.preventDefault();
      event.stopPropagation();
      focusLayer(null);
    };
    if (dialog) dialog.addEventListener('cancel', cancel);
    else root?.addEventListener('keydown', keydown);
    return () => {
      dialog?.removeEventListener('cancel', cancel);
      root?.removeEventListener('keydown', keydown);
    };
  }, [mode, layerKey, focusLayer]);

  const choose = (next: DioramaMode) => {
    const s = scene.current;
    if (!s) return;
    if (next === s.mode) {
      if (next === 'concepts' && s.layer) focusLayer(null);
      return;
    }
    s.layer = null;
    s.extras.focusLayer(null);
    setLayerKey(null);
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
    const from = pointerStart.current;
    if (from && Math.hypot(event.clientX - from.x, event.clientY - from.y) > 5) return;
    if (mode === 'concepts' && s.layer === null) {
      const layer = s.extras.layerAt(event.clientX, event.clientY);
      if (layer !== null) focusLayer(layer);
      return;
    }
    const points =
      mode === 'model' || mode === 'relations'
        ? shape.towers.map((tower) => ({
            key: tower.table.id,
            at: new THREE.Vector3(tower.x, tower.top / 2, tower.z),
          }))
        : shape.atoms.flatMap((a, i) =>
            s.atoms.shown(i) &&
            (s.layer === null || shape.layers[shape.layerOf[i]]?.key === s.layer)
              ? [{ key: a.table.id, at: s.atoms.centre(i) }]
              : [],
          );
    const picked = s.stage.pick(event.clientX, event.clientY, points);
    if (picked) onTable(picked);
  };

  const selectedLayer =
    mode === 'concepts' ? shape.layers.find((l) => l.key === layerKey) : undefined;
  const labels = labelsOf(shape, mode, selectedLayer?.key);
  const linked = shape.arcs.length;
  const toCheck = shape.checks.reduce((n, c) => n + c.count, 0);

  return (
    <div className="diorama" data-mode={mode} data-layer={selectedLayer?.key}>
      <div
        ref={host}
        className="diorama-stage"
        onClick={press}
        onPointerDown={(event) => {
          pointerStart.current = { x: event.clientX, y: event.clientY };
        }}
        aria-hidden="true"
      />
      <div ref={overlay} className="diorama-overlay">
        <svg className="diorama-leaders" aria-hidden="true">
          {labels
            .filter((label) => label.kind === 'layer')
            .map((label) => (
              <path key={`${label.key}:${label.title}`} data-leader={label.key} />
            ))}
        </svg>
        {labels.map((label) =>
          label.kind === 'layer' ? (
            <button
              type="button"
              key={`${label.key}:${label.title}`}
              className="diorama-label diorama-label-layer"
              data-anchor={label.key}
              aria-label={t('diorama.openLayer', { name: label.title })}
              onClick={() => focusLayer(label.key.slice('layer:'.length))}
            >
              <b>{label.count?.toLocaleString()}</b>
              <span>{label.title}</span>
              {label.sub && <small>{label.sub}</small>}
            </button>
          ) : (
            <span
              aria-hidden="true"
              key={`${label.key}:${label.title}`}
              className={`diorama-label diorama-label-${label.kind}`}
              data-anchor={label.key}
            >
              {label.count !== undefined && <b>{label.count.toLocaleString()}</b>}
              <span>{label.title}</span>
              {label.sub && <small>{label.sub}</small>}
            </span>
          ),
        )}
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
        data-layer={selectedLayer ? 'true' : undefined}
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={spring.gentle}
      >
        {selectedLayer ? (
          <>
            <div className="diorama-layer-topline">
              <button type="button" className="diorama-layer-back" onClick={() => focusLayer(null)}>
                <ArrowLeft size={14} aria-hidden="true" />
                {t('diorama.allLayers')}
              </button>
              <kbd aria-hidden="true">Esc</kbd>
            </div>
            <h3>{selectedLayer.label}</h3>
            <p>
              {t('diorama.layerContents', {
                count: selectedLayer.atoms,
                tables: selectedLayer.tables,
              })}
            </p>
            {!selectedLayer.atoms && <p>{t('diorama.emptyLayer')}</p>}
          </>
        ) : (
          <>
            <p className="diorama-eyebrow">{t(`diorama.eyebrow.${mode}`)}</p>
            <p>{t(`diorama.caption.${mode}`)}</p>
            {mode === 'concepts' && <p>{t('diorama.pickLayer')}</p>}
          </>
        )}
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

function labelsOf(shape: Diorama, mode: DioramaMode, layer?: string): Label[] {
  if (mode === 'concepts' && layer) {
    const index = shape.layers.findIndex((l) => l.key === layer);
    const tables = new Set(
      shape.atoms.filter((_, i) => shape.layerOf[i] === index).map((a) => a.table.id),
    );
    return shape.towers
      .filter((tower) => tables.has(tower.table.id))
      .map((tower) => ({
        key: `tower:${tower.table.id}`,
        kind: 'tower',
        title: tableTitle(tower.table),
      }));
  }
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
  focusLayer: (key: string | null) => void;
  layerAt: (x: number, y: number) => string | null;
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
  const layerObjects = new Map<string, { plate: THREE.Mesh; rim: THREE.LineLoop }>();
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
    plate.userData.layer = layer.key;
    layerObjects.set(layer.key, { plate, rim });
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
    focusLayer(key) {
      for (const [id, { plate, rim }] of layerObjects) {
        plate.visible = rim.visible = key === null || id === key;
      }
    },
    layerAt(x, y) {
      const rect = stage.canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return null;
      const ray = new THREE.Raycaster();
      ray.setFromCamera(
        new THREE.Vector2(
          ((x - rect.left) / rect.width) * 2 - 1,
          -((y - rect.top) / rect.height) * 2 + 1,
        ),
        stage.camera,
      );
      stage.scene.updateMatrixWorld(true);
      const [hit] = ray.intersectObjects(
        [...layerObjects.values()].map(({ plate }) => plate),
        false,
      );
      return hit ? String(hit.object.userData.layer) : null;
    },
  };
}
