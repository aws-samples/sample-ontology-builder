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
      this.controls.target.lerpVectors(from, view.target, t);
      this.size = size + (view.size - size) * t;
      // The camera alone: the canvas keeps its size (resizing it each frame reallocates it).
      this.project();
    });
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
