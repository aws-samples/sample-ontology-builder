import { motion } from 'motion/react';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import * as THREE from 'three';
import { Atoms } from '../../components/diorama/atoms';
import { placeLabels } from '../../components/diorama/overlay';
import { Stage, type Area, type Rect } from '../../components/diorama/stage';
import { prefersReducedMotion, spring } from '../../components/motion';
import type { AnswerRead } from '../../lib/answer-basis';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import { answerModel, STEPS, type AnswerModel, type AnswerStep } from './answer-diorama';
import '../source/diorama.css';

const EDGE = new THREE.Color('#aed7de');
const LINK = new THREE.Color('#9dc9d4');
const PAD = 0.08;

/**
 * Where a step's model may be drawn, as measured now (the caption is the step's own):
 * below the step tabs, the whole width while it stays off the caption at the top left;
 * else right of the caption, or below it.
 */
function clearOf(
  canvas: HTMLElement,
  tabs: HTMLElement | null,
  caption: HTMLElement | null,
): { areas: Area[]; avoid: Rect[] } {
  const box = canvas.getBoundingClientRect();
  if (!box.width || !box.height) return { areas: [{}], avoid: [] };
  const gap = 8;
  const top = tabs ? (tabs.getBoundingClientRect().bottom + gap - box.top) / box.height : 0;
  if (!caption) return { areas: [{ top }], avoid: [] };
  const c = caption.getBoundingClientRect();
  const x1 = (c.right + gap - box.left) / box.width;
  const y1 = (c.bottom + gap - box.top) / box.height;
  return {
    areas: [{ top }, { top, left: x1 }, { top: Math.max(top, y1) }],
    avoid: [{ x0: 0, y0: 0, x1, y1 }],
  };
}

/** The camera moved to hold the step's model, clear of what is written over the canvas. */
function frame(
  stage: Stage,
  bounds: THREE.Box3,
  ms: number,
  over: { canvas: HTMLElement | null; tabs: HTMLElement | null; caption: HTMLElement | null },
) {
  if (!over.canvas) return;
  stage.fitTo(bounds, ms, { pad: PAD, ...clearOf(over.canvas, over.tabs, over.caption) });
}

/**
 * How one answer was made, as a model a reader steps through (answer-diorama.ts): the
 * tables it read, the joins, its rows through what kept some out, and its result.
 */
export default function AnswerDiorama({
  answer,
  read,
  snapshot,
}: {
  answer: Answer;
  read: AnswerRead;
  snapshot: KnowledgeSnapshot | undefined;
}) {
  const { t } = useTranslation('project');
  const host = useRef<HTMLDivElement>(null);
  const overlay = useRef<HTMLDivElement>(null);
  const tabs = useRef<HTMLElement>(null);
  const captionBox = useRef<HTMLElement>(null);
  const [step, setStep] = useState<AnswerStep>('read');
  const model = useMemo(
    () =>
      answerModel(answer, read, snapshot, {
        period: (start, end) => `${start ?? '…'} ~ ${end ?? '…'}`,
        hidden: t('basis.hiddenRule'),
      }),
    [answer, read, snapshot, t],
  );
  const scene = useRef<{
    stage: Stage;
    atoms: Atoms;
    show: (s: AnswerStep, ms: number) => void;
    step: AnswerStep;
    framed: AnswerStep;
  } | null>(null);

  useEffect(() => {
    if (!host.current) return;
    const still = prefersReducedMotion();
    const stage = new Stage(host.current, { still });
    const atoms = new Atoms(model.count, EDGE);
    stage.scene.add(atoms.group);
    atoms.set((i) => {
      const p = model.place('read', i);
      return still ? p : { ...p, y: p.y - 50, alpha: 0 };
    });
    atoms.outline(() => ({ color: EDGE, alpha: 0.3 }));
    atoms.fly((i) => model.place('read', i), {
      duration: still ? 0 : 1400,
      stagger: 0.55,
      arc: 0,
      order: (i) => model.place('read', i).y / 120,
    });
    stage.move((at) => atoms.update(at));
    frame(stage, model.bounds('read'), 0, {
      canvas: host.current,
      tabs: tabs.current,
      caption: captionBox.current,
    });
    const show = buildExtras(stage, model);
    for (const tower of model.towers) {
      stage.anchor(`tower:${tower.id}`, () =>
        scene.current && scene.current.step !== 'group'
          ? new THREE.Vector3(tower.x, tower.top + 6, tower.z)
          : null,
      );
    }
    for (const sieve of model.sieves) {
      stage.anchor(`sieve:${sieve.key}`, () =>
        scene.current?.step === 'filter' ? new THREE.Vector3(sieve.x, 58, -46) : null,
      );
    }
    for (const axis of model.axes) {
      stage.anchor(axis.key, () =>
        scene.current?.step === 'group' ? new THREE.Vector3(axis.x, 0, axis.z) : null,
      );
    }
    for (const bar of model.bars) {
      stage.anchor(`bar:${bar.key}`, () =>
        scene.current?.step === 'group' ? new THREE.Vector3(bar.x, bar.h + 4, bar.z) : null,
      );
    }
    const stop = stage.onFrame((at) => placeLabels(overlay.current, at));
    scene.current = { stage, atoms, show, step: 'read', framed: 'read' };
    return () => {
      stop();
      atoms.dispose();
      stage.dispose();
      scene.current = null;
    };
  }, [model]);

  const go = (next: AnswerStep) => {
    const s = scene.current;
    if (!s || next === s.step) return;
    const flight = model.flight(s.step, next);
    s.atoms.fly((i) => model.place(next, i), {
      ...flight,
      duration: s.stage.still ? 0 : flight.duration,
    });
    s.atoms.outline((i) =>
      next === 'join' && model.keyed[i]
        ? { color: LINK, alpha: 0.9 }
        : { color: EDGE, alpha: next === 'join' ? 0.12 : 0.3 },
    );
    s.stage.move((at) => s.atoms.update(at));
    s.show(next, s.stage.still ? 0 : 700);
    s.step = next;
    setStep(next);
  };

  // Framed once the step's own caption is laid out, so the model clears it.
  useLayoutEffect(() => {
    const s = scene.current;
    if (!s || s.framed === step) return;
    s.framed = step;
    frame(s.stage, model.bounds(step), s.stage.still ? 0 : 1300, {
      canvas: host.current,
      tabs: tabs.current,
      caption: captionBox.current,
    });
  });

  const labels = [
    ...model.towers.map((tower) => ({
      key: `tower:${tower.id}`,
      kind: 'tower',
      title: tower.label,
      value: '',
    })),
    ...model.sieves.map((sieve) => ({
      key: `sieve:${sieve.key}`,
      kind: 'tower',
      title: sieve.label,
      value: t(`diorama.sieve.${sieve.kind}`),
    })),
    ...model.axes.map((axis) => ({ key: axis.key, kind: 'axis', title: axis.label, value: '' })),
    // A value over each bar when they are few; over the highest alone when they are many.
    ...model.bars
      .filter((bar, _, all) => all.length <= 8 || bar.h === Math.max(...all.map((b) => b.h)))
      .map((bar) => ({
        key: `bar:${bar.key}`,
        kind: 'bar',
        title: model.bars.length <= 8 ? bar.label : '',
        value: bar.text,
      })),
  ];

  return (
    <div className="diorama diorama-answer" data-mode={step}>
      <div ref={host} className="diorama-stage" aria-hidden="true" />
      <div ref={overlay} className="diorama-overlay" aria-hidden="true">
        {labels.map((label) => (
          <span
            key={`${label.key}:${label.title}`}
            className={`diorama-label diorama-label-${label.kind}`}
            data-anchor={label.key}
          >
            {label.kind === 'bar' && <b>{label.value}</b>}
            <span>{label.title}</span>
            {label.kind !== 'bar' && label.value && <small>{label.value}</small>}
          </span>
        ))}
      </div>
      <nav ref={tabs} className="diorama-modes" aria-label={t('diorama.steps')}>
        {STEPS.map((s, n) => (
          <button key={s} type="button" aria-pressed={step === s} onClick={() => go(s)}>
            {step === s && (
              <motion.span
                layoutId="answer-step"
                className="diorama-mode-lit"
                transition={spring.snappy}
              />
            )}
            <small>{String(n + 1).padStart(2, '0')}</small>
            {t(`diorama.step.${s}`)}
          </button>
        ))}
      </nav>
      <motion.header
        key={step}
        ref={captionBox}
        className="diorama-caption"
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={spring.gentle}
      >
        <p className="diorama-eyebrow">{t(`diorama.eyebrow.${step}`)}</p>
        <p>{caption(model, step, t)}</p>
        {step === 'filter' && <p className="diorama-fine">{t('diorama.drawn')}</p>}
        {step === 'group' && model.more > 0 && (
          <p className="diorama-fine">{t('diorama.more', { count: model.more })}</p>
        )}
      </motion.header>
    </div>
  );
}

function caption(
  model: AnswerModel,
  step: AnswerStep,
  t: ReturnType<typeof useTranslation<'project'>>['t'],
) {
  if (step === 'read') return t('diorama.caption.read', { count: model.towers.length });
  if (step === 'join') {
    return model.joins.length
      ? t('diorama.caption.join', { count: model.joins.length })
      : t('diorama.caption.noJoin');
  }
  if (step === 'filter') {
    return model.sieves.length
      ? t('diorama.caption.filter', { count: model.sieves.length })
      : t('diorama.caption.noFilter');
  }
  return t('diorama.caption.group', { count: model.bars.length + model.more });
}

/** The joins' arcs, the sieves' glass, each shown in its step. */
function buildExtras(stage: Stage, model: AnswerModel) {
  const groups: { step: AnswerStep; materials: THREE.Material[]; peak: number[] }[] = [];
  const add = (step: AnswerStep, objects: THREE.Object3D[]) => {
    const materials = objects.map((o) => (o as THREE.Mesh).material as THREE.Material);
    objects.forEach((o) => stage.scene.add(o));
    const peak = materials.map((m) => m.opacity);
    materials.forEach((m) => {
      m.transparent = true;
      m.depthWrite = false;
      m.opacity = 0;
    });
    groups.push({ step, materials, peak });
  };
  const at = (i: number) => {
    const p = model.place('join', i);
    return new THREE.Vector3(p.x, p.y, p.z);
  };
  add(
    'join',
    model.joins.map(({ from, to }) => {
      const a = at(from);
      const b = at(to);
      const mid = a.clone().add(b).multiplyScalar(0.5);
      mid.y = Math.max(a.y, b.y) + 20 + a.distanceTo(b) * 0.35;
      return new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(
          new THREE.QuadraticBezierCurve3(a, mid, b).getPoints(40),
        ),
        new THREE.LineBasicMaterial({ color: LINK, opacity: 0.9 }),
      );
    }),
  );
  add(
    'filter',
    model.sieves.flatMap((sieve) => {
      const color = sieve.kind === 'rule' ? new THREE.Color('#f6c76f') : new THREE.Color('#9dc9d4');
      const glass = new THREE.Mesh(
        new THREE.PlaneGeometry(90, 56),
        new THREE.MeshBasicMaterial({ color, opacity: 0.1, side: THREE.DoubleSide }),
      );
      glass.rotation.y = Math.PI / 2;
      glass.position.set(sieve.x, 28, 0);
      const rim = new THREE.LineSegments(
        new THREE.EdgesGeometry(new THREE.PlaneGeometry(90, 56)),
        new THREE.LineBasicMaterial({ color, opacity: 0.6 }),
      );
      rim.rotation.y = Math.PI / 2;
      rim.position.copy(glass.position);
      return [glass, rim];
    }),
  );
  let now: AnswerStep = 'read';
  return (step: AnswerStep, ms: number) => {
    for (const g of groups) {
      const on = g.step === step;
      if (on === (g.step === now)) continue;
      stage.tween(`fade:${g.step}`, on ? 0 : 1, on ? 1 : 0, ms, (v) =>
        g.materials.forEach((m, n) => (m.opacity = g.peak[n] * v)),
      );
    }
    now = step;
  };
}
