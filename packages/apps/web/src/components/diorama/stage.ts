import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';

/**
 * The table a diorama stands on: a renderer, an isometric camera a reader can turn and
 * zoom, and a frame loop that runs only while something moves. What is drawn on it (atoms,
 * arcs, plates) is added to `scene`; what is written beside it (labels, counts) is HTML,
 * placed each frame over the points `anchor` names.
 */

export type View = { target: THREE.Vector3; size: number };

type Tween = { from: number; to: number; start: number; ms: number; set: (v: number) => void };

const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);

/** A part of the frame left clear, as shares of its width and height from each side. */
export type Area = { top?: number; right?: number; bottom?: number; left?: number };
/** A box over the frame, as shares of its width (`x0`, `x1`) and height (`y0`, `y1`). */
export type Rect = { x0: number; y0: number; x1: number; y1: number };

export class Stage {
  readonly scene = new THREE.Scene();
  readonly camera: THREE.OrthographicCamera;
  private readonly renderer: THREE.WebGLRenderer;
  private readonly controls: OrbitControls;
  private readonly host: HTMLElement;
  private readonly resize: ResizeObserver;
  private readonly tweens = new Map<string, Tween>();
  private readonly movers = new Set<(at: number) => boolean>();
  private readonly anchors = new Map<string, () => THREE.Vector3 | null>();
  private frame = 0;
  private size = 600;
  private watchers = new Set<(at: (key: string) => { x: number; y: number } | null) => void>();
  readonly still: boolean;

  constructor(host: HTMLElement, { still }: { still: boolean }) {
    this.host = host;
    this.still = still;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.setClearColor(0x000000, 0);
    host.appendChild(this.renderer.domElement);
    this.camera = new THREE.OrthographicCamera(-1, 1, 1, -1, -5000, 5000);
    // Isometric: looked at from a corner, a little more from above than across.
    this.camera.position.set(900, 760, 900);
    this.camera.lookAt(0, 0, 0);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = !still;
    this.controls.enablePan = true;
    this.controls.minPolarAngle = 0.35;
    this.controls.maxPolarAngle = 1.15;
    this.controls.addEventListener('change', () => this.wake());
    this.controls.addEventListener('start', () => {
      this.tweens.delete('camera');
      this.tweens.delete('model-zoom');
    });
    this.scene.add(new THREE.AmbientLight(0xffffff, 1));
    this.resize = new ResizeObserver(() => this.fit());
    this.resize.observe(host);
    this.fit();
  }

  /** The point a label follows, by name (its world position, or null: not shown). */
  anchor(key: string, at: () => THREE.Vector3 | null) {
    this.anchors.set(key, at);
  }

  clearAnchors(prefix = '') {
    for (const key of [...this.anchors.keys()])
      if (key.startsWith(prefix)) this.anchors.delete(key);
  }

  /** Called each drawn frame with where each anchor is on the screen, in CSS pixels. */
  onFrame(watch: (at: (key: string) => { x: number; y: number } | null) => void) {
    this.watchers.add(watch);
    this.wake();
    return () => this.watchers.delete(watch);
  }

  /** Something that moves until it returns false. */
  move(step: (at: number) => boolean) {
    this.movers.add(step);
    this.wake();
  }

  /** A number tweened by name: a second tween of the same name replaces the first. */
  tween(name: string, from: number, to: number, ms: number, set: (v: number) => void) {
    if (this.still || ms <= 0) {
      this.tweens.delete(name);
      set(to);
      this.wake();
      return;
    }
    this.tweens.set(name, { from, to, start: performance.now(), ms, set });
    this.wake();
  }

  /** The camera moved to look at `view` (its centre, how much of the scene it holds). */
  look(view: View, ms: number) {
    const from = this.controls.target.clone();
    const size = this.size;
    this.tween('camera', 0, 1, ms, (t) => {
      // Translate the eye with its target. Moving only the target rotates the camera
      // and invalidates the screen-space bounds used by fitTo (especially after a layer).
      const previous = this.controls.target.clone();
      this.controls.target.lerpVectors(from, view.target, t);
      this.camera.position.add(this.controls.target.clone().sub(previous));
      this.size = size + (view.size - size) * t;
      // The camera alone: the canvas keeps its size (resizing it each frame reallocates it).
      this.project();
    });
  }

  /**
   * The camera moved to hold `box` whole as it is looked at now, `pad` of the frame left
   * around it, in one of `areas`: each the frame less what is written over the canvas, as
   * shares of its width (`left`, `right`) and height (`top`, `bottom`), its middle at the
   * area's middle. The area holding it largest whose content, padded, stays off every box
   * in `avoid` (shares of the frame); the largest of all when none does, the first on a tie.
   */
  fitTo(
    box: THREE.Box3,
    ms: number,
    { pad = 0.08, areas = [{}], avoid = [] }: { pad?: number; areas?: Area[]; avoid?: Rect[] } = {},
  ) {
    const { clientWidth: w, clientHeight: h } = this.host;
    if (!w || !h || box.isEmpty()) return;
    // Finish a drag's remaining inertia before measuring the new arrangement.
    const damping = this.controls.enableDamping;
    this.controls.enableDamping = false;
    this.controls.update();
    this.controls.enableDamping = damping;
    this.camera.updateMatrixWorld();
    const across = new THREE.Vector3().setFromMatrixColumn(this.camera.matrixWorld, 0);
    const up = new THREE.Vector3().setFromMatrixColumn(this.camera.matrixWorld, 1);
    const centre = box.getCenter(new THREE.Vector3());
    let x = 0;
    let y = 0;
    for (const cx of [box.min.x, box.max.x])
      for (const cy of [box.min.y, box.max.y])
        for (const cz of [box.min.z, box.max.z]) {
          const d = new THREE.Vector3(cx, cy, cz).sub(centre);
          x = Math.max(x, Math.abs(d.dot(across)));
          y = Math.max(y, Math.abs(d.dot(up)));
        }
    const aspect = w / h;
    const fits = areas.flatMap((a) => {
      const area = { top: 0, right: 0, bottom: 0, left: 0, ...a };
      const tall = 1 - 2 * pad - area.top - area.bottom;
      const wide = (1 - 2 * pad - area.left - area.right) * aspect;
      if (tall <= 0 || wide <= 0) return [];
      const size = Math.max((2 * y) / tall, (2 * x) / wide, 1);
      // Where the content then lies, padded, as shares of the frame.
      const mx = (area.left + 1 - area.right) / 2;
      const my = (area.top + 1 - area.bottom) / 2;
      const hx = x / (size * aspect) + pad;
      const hy = y / size + pad;
      const clear = avoid.every(
        (r) => mx + hx <= r.x0 || r.x1 <= mx - hx || my + hy <= r.y0 || r.y1 <= my - hy,
      );
      return [{ size, area, clear }];
    });
    const pool = fits.some((f) => f.clear) ? fits.filter((f) => f.clear) : fits;
    const best = pool.reduce<(typeof fits)[number] | null>(
      (b, f) => (!b || f.size < b.size - 1e-6 ? f : b),
      null,
    );
    if (!best) return;
    const { size, area } = best;
    // The camera looks off the content's middle by half of what is kept on each side, so
    // the content sits at the middle of what is left clear.
    const target = centre
      .clone()
      .addScaledVector(up, ((area.top - area.bottom) * size) / 2)
      .addScaledVector(across, ((area.right - area.left) * size * aspect) / 2);
    this.look({ target, size }, ms);
  }

  /** Which atom-like thing is nearest a click, among the points `points` names. */
  pick(clientX: number, clientY: number, points: { key: string; at: THREE.Vector3 }[]) {
    const rect = this.renderer.domElement.getBoundingClientRect();
    let best: string | null = null;
    let nearest = 18 * 18;
    for (const p of points) {
      const s = this.toScreen(p.at, rect);
      const d = (s.x - (clientX - rect.left)) ** 2 + (s.y - (clientY - rect.top)) ** 2;
      if (d < nearest) {
        nearest = d;
        best = p.key;
      }
    }
    return best;
  }

  get canvas() {
    return this.renderer.domElement;
  }

  private toScreen(point: THREE.Vector3, rect: DOMRect) {
    const v = point.clone().project(this.camera);
    return { x: ((v.x + 1) / 2) * rect.width, y: ((1 - v.y) / 2) * rect.height };
  }

  private fit() {
    const { clientWidth: w, clientHeight: h } = this.host;
    if (!w || !h) return;
    this.renderer.setSize(w, h);
    this.project();
  }

  /** The camera's frustum for the canvas as it is and the scene's size now. */
  private project() {
    const { clientWidth: w, clientHeight: h } = this.host;
    if (!w || !h) return;
    const aspect = w / h;
    this.camera.left = (-this.size * aspect) / 2;
    this.camera.right = (this.size * aspect) / 2;
    this.camera.top = this.size / 2;
    this.camera.bottom = -this.size / 2;
    this.camera.updateProjectionMatrix();
    this.wake();
  }

  private wake() {
    if (!this.frame) this.frame = requestAnimationFrame(this.loop);
  }

  private loop = (at: number) => {
    this.frame = 0;
    let moving = this.controls.update();
    for (const [name, t] of this.tweens) {
      const p = Math.min((at - t.start) / t.ms, 1);
      t.set(t.from + (t.to - t.from) * ease(Math.max(p, 0)));
      if (p >= 1) this.tweens.delete(name);
      else moving = true;
    }
    for (const step of this.movers) {
      if (step(at)) moving = true;
      else this.movers.delete(step);
    }
    this.renderer.render(this.scene, this.camera);
    if (this.watchers.size) {
      const rect = this.renderer.domElement.getBoundingClientRect();
      const at = (key: string) => {
        const point = this.anchors.get(key)?.();
        return point ? this.toScreen(point, rect) : null;
      };
      for (const watch of this.watchers) watch(at);
    }
    if (moving) this.wake();
  };

  dispose() {
    cancelAnimationFrame(this.frame);
    this.resize.disconnect();
    // The controls listen on the document the canvas is in, and leave the one it is in
    // when they are disposed. React has taken the canvas out of the page by the time an
    // effect cleans up, so they would leave a detached root and stay on the document,
    // keeping this whole stage (its WebGL context too) alive: one more each opening. The
    // canvas is put back for that moment, never painted.
    const canvas = this.renderer.domElement;
    if (!canvas.isConnected) document.body.appendChild(canvas);
    this.controls.dispose();
    this.scene.traverse((o) => {
      const thing = o as THREE.Mesh;
      thing.geometry?.dispose();
      const material = thing.material as THREE.Material | THREE.Material[] | undefined;
      if (Array.isArray(material)) material.forEach((m) => m.dispose());
      else material?.dispose();
    });
    // Its WebGL context given back now, not when it is collected: a page holds few.
    this.renderer.forceContextLoss();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
