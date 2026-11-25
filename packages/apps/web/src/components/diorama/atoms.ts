import * as THREE from 'three';

/**
 * Many boxes in one draw call each, every one moved by a tween: an atom has a place (its
 * centre, its size, its colour, how opaque it is), and a layout is where each atom is.
 * Moving to another layout flies each atom from where it is to where it goes, one after
 * another (`order`), along an arc over the scene, landing softly. Nothing is made or
 * dropped between layouts: the same atom is always the same box.
 */

export type Place = {
  x: number;
  y: number;
  z: number;
  w: number;
  h: number;
  d: number;
  color: THREE.Color;
  alpha: number;
};

export type Flight = {
  /** Milliseconds, for the whole of it (the last atom lands then). */
  duration: number;
  /** The share of `duration` the atoms take to set off, one after another. */
  stagger: number;
  /** How high an atom rises in flight, in scene units (0: along a straight line). */
  arc: number;
  /** When each atom sets off, 0 (first) to 1 (last). */
  order?: (i: number) => number;
};

// x, y, z, w, h, d, r, g, b, alpha
const N = 10;

const VERTEX = /* glsl */ `
  attribute vec3 aOffset;
  attribute vec3 aScale;
  attribute vec4 aColor;
  varying vec4 vColor;
  varying vec3 vNormal;
  void main() {
    vColor = aColor;
    vNormal = normal;
    vec3 p = position * aScale + aOffset;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
  }
`;

const FRAGMENT = /* glsl */ `
  uniform float uPass;
  uniform float uEdge;
  varying vec4 vColor;
  varying vec3 vNormal;
  void main() {
    float a = vColor.a;
    if (a < 0.01) discard;
    // One draw for what is opaque, one for what is not: never both for one atom.
    if (uPass < 0.5 && a < 0.995) discard;
    if (uPass > 0.5 && a >= 0.995) discard;
    vec3 light = normalize(vec3(0.45, 1.0, 0.65));
    float shade = uEdge > 0.5 ? 1.0 : 0.62 + 0.38 * max(dot(normalize(vNormal), light), 0.0);
    gl_FragColor = vec4(vColor.rgb * shade, a);
    // The colours are THREE's (linear); shown as the line materials show theirs, so a
    // scene token (tokens.css --scene-*) is the colour seen.
    #include <colorspace_fragment>
  }
`;

const easeInOutCubic = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);

export class Atoms {
  readonly count: number;
  readonly group = new THREE.Group();
  private readonly from: Float32Array;
  private readonly to: Float32Array;
  private readonly now: Float32Array;
  private readonly delay: Float32Array;
  private readonly lift: Float32Array;
  private readonly offset: THREE.InstancedBufferAttribute;
  private readonly scale: THREE.InstancedBufferAttribute;
  private readonly color: THREE.InstancedBufferAttribute;
  private flight: (Flight & { start: number }) | null = null;

  constructor(count: number, edgeColor: THREE.Color) {
    this.count = count;
    this.from = new Float32Array(count * N);
    this.to = new Float32Array(count * N);
    this.now = new Float32Array(count * N);
    this.delay = new Float32Array(count);
    this.lift = new Float32Array(count);
    for (let i = 0; i < count; i++) {
      // A lift of its own, so a flock does not move as one sheet.
      this.lift[i] = 0.45 + 0.55 * fract(Math.sin(i * 12.9898) * 43758.5453);
    }
    this.offset = new THREE.InstancedBufferAttribute(new Float32Array(count * 3), 3);
    this.scale = new THREE.InstancedBufferAttribute(new Float32Array(count * 3), 3);
    this.color = new THREE.InstancedBufferAttribute(new Float32Array(count * 4), 4);
    for (const a of [this.offset, this.scale, this.color]) a.setUsage(THREE.DynamicDrawUsage);

    const box = new THREE.BoxGeometry(1, 1, 1);
    const solid = new THREE.InstancedBufferGeometry();
    solid.index = box.index;
    solid.setAttribute('position', box.getAttribute('position'));
    solid.setAttribute('normal', box.getAttribute('normal'));
    this.share(solid);
    const edges = new THREE.InstancedBufferGeometry();
    const lines = new THREE.EdgesGeometry(box);
    edges.setAttribute('position', lines.getAttribute('position'));
    edges.setAttribute('normal', lines.getAttribute('position'));
    this.share(edges);
    edges.setAttribute(
      'aColor',
      new THREE.InstancedBufferAttribute(new Float32Array(count * 4), 4).setUsage(
        THREE.DynamicDrawUsage,
      ),
    );

    const material = (pass: number, transparent: boolean) =>
      new THREE.ShaderMaterial({
        vertexShader: VERTEX,
        fragmentShader: FRAGMENT,
        uniforms: { uPass: { value: pass }, uEdge: { value: 0 } },
        transparent,
        depthWrite: !transparent,
      });
    const opaque = new THREE.Mesh(solid, material(0, false));
    const glass = new THREE.Mesh(solid, material(1, true));
    glass.renderOrder = 1;
    const edgeMaterial = new THREE.ShaderMaterial({
      vertexShader: VERTEX,
      fragmentShader: FRAGMENT,
      uniforms: { uPass: { value: 1 }, uEdge: { value: 1 } },
      transparent: true,
      depthWrite: false,
    });
    const outline = new THREE.LineSegments(edges, edgeMaterial);
    outline.renderOrder = 2;
    for (const m of [opaque, glass, outline]) m.frustumCulled = false;
    this.group.add(opaque, glass, outline);
    this.edgeColor = edgeColor;
    this.edges = edges.getAttribute('aColor') as THREE.InstancedBufferAttribute;
  }

  private readonly edgeColor: THREE.Color;
  private readonly edges: THREE.InstancedBufferAttribute;
  /** How strongly each atom's outline shows, 0 to 1, and in which colour. */
  private edgeOf: (i: number) => { color: THREE.Color; alpha: number } = () => ({
    color: this.edgeColor,
    alpha: 0.35,
  });

  private share(geometry: THREE.InstancedBufferGeometry) {
    geometry.setAttribute('aOffset', this.offset);
    geometry.setAttribute('aScale', this.scale);
    if (geometry.getAttribute('aColor') === undefined) geometry.setAttribute('aColor', this.color);
    geometry.instanceCount = this.count;
  }

  /** Where atom `i` is, now: its centre (for a label, or a pick). */
  centre(i: number): THREE.Vector3 {
    const k = i * N;
    return new THREE.Vector3(this.now[k], this.now[k + 1], this.now[k + 2]);
  }

  /** Whether atom `i` shows at all now. */
  shown(i: number): boolean {
    return this.now[i * N + 9] > 0.05;
  }

  /** Every atom put at once where `place` says, nothing flown. */
  set(place: (i: number) => Place) {
    for (let i = 0; i < this.count; i++) write(this.now, i, place(i));
    this.to.set(this.now);
    this.flight = null;
    this.upload();
  }

  /** Every atom flown from where it is to where `place` says. */
  fly(place: (i: number) => Place, flight: Flight) {
    this.from.set(this.now);
    for (let i = 0; i < this.count; i++) {
      write(this.to, i, place(i));
      this.delay[i] = flight.order ? flight.order(i) : 0;
    }
    if (flight.duration <= 0) {
      this.now.set(this.to);
      this.flight = null;
      this.upload();
      return;
    }
    this.flight = { ...flight, start: performance.now() };
  }

  /** The outline each atom gets, from the next frame on. */
  outline(edge: (i: number) => { color: THREE.Color; alpha: number }) {
    this.edgeOf = edge;
    this.upload();
  }

  /** One frame: true while atoms are still in flight. */
  update(at: number): boolean {
    const f = this.flight;
    if (!f) return false;
    const travel = f.duration * (1 - f.stagger);
    let moving = false;
    for (let i = 0; i < this.count; i++) {
      const start = this.delay[i] * f.duration * f.stagger;
      const t = Math.min(Math.max((at - f.start - start) / travel, 0), 1);
      if (t < 1) moving = true;
      const e = easeInOutCubic(t);
      const k = i * N;
      for (let j = 0; j < N; j++) {
        this.now[k + j] = this.from[k + j] + (this.to[k + j] - this.from[k + j]) * e;
      }
      this.now[k + 1] += Math.sin(Math.PI * e) * f.arc * this.lift[i];
    }
    if (!moving) this.flight = null;
    this.upload();
    return moving;
  }

  private upload() {
    const o = this.offset.array as Float32Array;
    const s = this.scale.array as Float32Array;
    const c = this.color.array as Float32Array;
    const e = this.edges.array as Float32Array;
    for (let i = 0; i < this.count; i++) {
      const k = i * N;
      o[i * 3] = this.now[k];
      o[i * 3 + 1] = this.now[k + 1];
      o[i * 3 + 2] = this.now[k + 2];
      s[i * 3] = this.now[k + 3];
      s[i * 3 + 1] = this.now[k + 4];
      s[i * 3 + 2] = this.now[k + 5];
      c[i * 4] = this.now[k + 6];
      c[i * 4 + 1] = this.now[k + 7];
      c[i * 4 + 2] = this.now[k + 8];
      c[i * 4 + 3] = this.now[k + 9];
      const edge = this.edgeOf(i);
      e[i * 4] = edge.color.r;
      e[i * 4 + 1] = edge.color.g;
      e[i * 4 + 2] = edge.color.b;
      e[i * 4 + 3] = edge.alpha * Math.min(this.now[k + 9] * 1.6, 1);
    }
    this.offset.needsUpdate = true;
    this.scale.needsUpdate = true;
    this.color.needsUpdate = true;
    this.edges.needsUpdate = true;
  }

  dispose() {
    this.group.traverse((o) => {
      if (o instanceof THREE.Mesh || o instanceof THREE.LineSegments) {
        o.geometry.dispose();
        (o.material as THREE.Material).dispose();
      }
    });
  }
}

function write(into: Float32Array, i: number, p: Place) {
  const k = i * N;
  into[k] = p.x;
  into[k + 1] = p.y;
  into[k + 2] = p.z;
  into[k + 3] = p.w;
  into[k + 4] = p.h;
  into[k + 5] = p.d;
  into[k + 6] = p.color.r;
  into[k + 7] = p.color.g;
  into[k + 8] = p.color.b;
  into[k + 9] = p.alpha;
}

const fract = (x: number) => x - Math.floor(x);
