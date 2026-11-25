import { motion } from 'motion/react';
import { Maximize2 } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import * as THREE from 'three';
import { Atoms } from '../../components/diorama/atoms';
import { scenePalette } from '../../components/diorama/scene-palette';
import { placeLabels } from '../../components/diorama/overlay';
import { Stage } from '../../components/diorama/stage';
import { prefersReducedMotion, spring } from '../../components/motion';
import { answerBasis, type AnswerRead } from '../../lib/answer-basis';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import { useTheme } from '../../lib/theme';
import { answerModel, STEPS, type AnswerModel, type AnswerStep } from './answer-diorama';
import '../source/diorama.css';
import './answer-diorama.css';

const PAD = 0.14;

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
  const [step, setStep] = useState<AnswerStep>('read');
  const currentStep = useRef<AnswerStep>('read');
  // Built again in a theme's colours when it changes (scene-palette.ts).
  const { key: theme } = useTheme();
  const model = useMemo(
    () =>
      answerModel(answer, read, snapshot, {
        period: (start, end) => `${start ?? '…'} ~ ${end ?? '…'}`,
        hidden: t('basis.hiddenRule'),
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the theme the colours are read in
    [answer, read, snapshot, t, theme],
  );
  const scene = useRef<{
    stage: Stage;
    atoms: Atoms;
    show: (s: AnswerStep, ms: number) => void;
    step: AnswerStep;
  } | null>(null);

  useEffect(() => {
    if (!host.current) return;
    const still = prefersReducedMotion();
    const initial = currentStep.current;
    const stage = new Stage(host.current, { still });
    const atoms = new Atoms(model.count, scenePalette().edge);
    stage.scene.add(atoms.group);
    atoms.set((i) => {
      const p = model.place(initial, i);
      return still ? p : { ...p, y: p.y - 50, alpha: 0 };
    });
    atoms.outline(() => ({ color: scenePalette().edge, alpha: 0.3 }));
    atoms.fly((i) => model.place(initial, i), {
      duration: still ? 0 : 1400,
      stagger: 0.55,
      arc: 0,
      order: (i) => model.place(initial, i).y / 120,
    });
    stage.move((at) => atoms.update(at));
    stage.fitTo(model.bounds(initial), 0, { pad: PAD });
    const show = buildExtras(stage, model);
    show(initial, 0);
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
    const stop = stage.onFrame((at) =>
      placeLabels(overlay.current, at, { bounded: true, avoidOverlap: true }),
    );
    scene.current = { stage, atoms, show, step: initial };
    const resized = new ResizeObserver(() => {
      stage.fitTo(model.bounds(currentStep.current), 0, { pad: PAD });
    });
    resized.observe(host.current);
    return () => {
      resized.disconnect();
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
        ? { color: scenePalette().lit, alpha: 0.9 }
        : { color: scenePalette().edge, alpha: next === 'join' ? 0.12 : 0.3 },
    );
    s.stage.move((at) => s.atoms.update(at));
    s.show(next, s.stage.still ? 0 : 700);
    s.step = next;
    currentStep.current = next;
    s.stage.fitTo(model.bounds(next), s.stage.still ? 0 : 700, { pad: PAD });
    setStep(next);
  };

  const labels = [
    ...model.towers.map((tower) => ({
      key: `tower:${tower.id}`,
      kind: 'tower',
      title: tower.label,
      value: '',
    })),
    ...model.sieves.map((sieve, index) => ({
      key: `sieve:${sieve.key}`,
      kind: 'marker',
      title: String(index + 1),
      value: '',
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
  const records =
    step === 'filter'
      ? model.sieves.map((sieve) => ({
          label: sieve.label,
          detail: t(`diorama.sieve.${sieve.kind}`),
        }))
      : step === 'group'
        ? model.bars.map((bar) => ({ label: bar.label, detail: bar.text }))
        : step === 'join'
          ? (answerBasis(answer, snapshot).read?.joins.map((join) => ({
              label: `${join.from} → ${join.to}`,
              detail: join.on,
            })) ?? [])
          : model.towers.map((tower) => ({ label: tower.label, detail: '' }));

  return (
    <div className="diorama diorama-answer answer-model" data-mode={step}>
      <nav className="diorama-modes" aria-label={t('diorama.steps')}>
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
      <div className="answer-model-viewport">
        <div ref={host} className="diorama-stage" aria-hidden="true" />
        <div ref={overlay} className="diorama-overlay" aria-hidden="true">
          {labels.map((label) => (
            <span
              key={`${label.key}:${label.title}`}
              className={`diorama-label diorama-label-${label.kind}`}
              data-anchor={label.key}
              title={label.title}
            >
              {label.kind === 'bar' && <b>{label.value}</b>}
              <span>{label.title}</span>
            </span>
          ))}
        </div>
        <button
          type="button"
          className="answer-model-fit"
          aria-label={t('diorama.fit')}
          onClick={() => scene.current?.stage.fitTo(model.bounds(step), 0, { pad: PAD })}
        >
          <Maximize2 size={15} />
        </button>
      </div>
      <div className="diorama-caption">
        <p>{caption(model, step, t)}</p>
        {step === 'filter' && <p className="diorama-fine">{t('diorama.drawn')}</p>}
        {step === 'group' && model.more > 0 && (
          <p className="diorama-fine">{t('diorama.more', { count: model.more })}</p>
        )}
      </div>
      {records.length > 0 && (
        <ol className="answer-model-records" aria-label={t(`diorama.step.${step}`)}>
          {records.map((record, index) => (
            <li key={index}>
              <span className="answer-model-number" aria-hidden="true">
                {index + 1}
              </span>
              <div>
                <span>{record.label}</span>
                {record.detail && <small>{record.detail}</small>}
              </div>
            </li>
          ))}
        </ol>
      )}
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
        new THREE.LineBasicMaterial({ color: scenePalette().lit, opacity: 0.9 }),
      );
    }),
  );
  add(
    'filter',
    model.sieves.flatMap((sieve) => {
      const color = sieve.kind === 'rule' ? scenePalette().warning : scenePalette().lit;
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
