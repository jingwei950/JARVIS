// @ts-nocheck
// The JARVIS centre visual, ported from the "JARVIS HUD" design board (Hud.dc.html).
// Five looks share one rig: reticle (default), armillary, eclipse, constellation, galaxy.
// It rests as a flat reticle (opened up only while starting or reconnecting), comes alive when you talk, and docks at the bottom right while a
// report or the camera is showing. Only the inputs changed in the port: the voice level now
// comes from Python instead of a made-up curve, and muted and sleeping have their own targets.
import * as THREE from 'three';

export type Vis = 'idle' | 'listening' | 'thinking' | 'speaking' | 'rest' | 'muted' | 'sleeping';
export type Look = 'reticle' | 'armillary' | 'eclipse' | 'constellation' | 'galaxy';

export const LOOKS: Look[] = ['reticle', 'armillary', 'eclipse', 'constellation', 'galaxy'];

export interface ReticleInputs {
  vis: Vis;
  dock: boolean;
  accent: string;
  word: string;
  look: Look;
  level: number; // 0..1, the live voice level (mic while listening, voice while speaking)
  plain?: boolean; // black background, for blending over the live camera as light only
}

const W = 1440;
const H = 900;
const HOME: [number, number] = [720, 430];
const DOCK: [number, number] = [1230, 700];

function rng(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export class ReticleEngine {
  private G: any = null;
  private p = { open: 1, dock: 0, glow: 0.45, lit: 0, sweep: 0, spinK: 1, wobK: 1, pulse: 0, env: 0, reveal: 0, dim: 0 };
  // Idle play: while resting or asleep the rig opens up (the exploded view) now and then, at
  // random times, for a random while and by a random amount, then folds back to the reticle.
  private burst = { wait: 4 + Math.random() * 6, left: 0, amt: 0, rate: 2.2 };
  private t = 0;
  private last = performance.now();
  private raf = 0;
  private reduced = false;
  private inputs: ReticleInputs = { vis: 'idle', dock: false, accent: '#FF3D6E', word: 'JARVIS', look: 'reticle', level: 0 };
  private disposed = false;
  readonly ok: boolean;

  constructor(private canvas: HTMLCanvasElement, pixelRatio = 1) {
    this.reduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    this.ok = this.init(pixelRatio);
    if (this.ok) {
      this.tick = this.tick.bind(this);
      this.raf = requestAnimationFrame(this.tick);
      if (document.fonts && document.fonts.load) {
        document.fonts.load('800 150px Manrope').then(() => { if (this.G) this.paintName(this.G); }).catch(() => {});
      }
    }
  }

  set(inputs: Partial<ReticleInputs>) {
    Object.assign(this.inputs, inputs);
    const G = this.G;
    if (G && 'plain' in inputs) {
      const bg = inputs.plain ? new G.T.Color(0, 0, 0) : G.bg;
      for (const k in G.looks) G.looks[k].scene.background = bg;
    }
  }

  setPixelRatio(pr: number) {
    if (!this.G) return;
    this.G.renderer.setPixelRatio(Math.min(Math.max(pr, 0.5), 2));
    this.G.renderer.setSize(W, H, false);
  }

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.raf);
    if (this.G) {
      try { this.G.renderer.dispose(); } catch (e) { /* ignore */ }
      this.G = null;
    }
  }

  private tick(now: number) {
    if (this.disposed) return;
    this.raf = requestAnimationFrame(this.tick);
    const dt = Math.min(0.05, Math.max(0, (now - this.last) / 1000));
    this.last = now;
    if (!this.reduced) this.t += dt;
    this.update(dt);
  }

  // --- geometry helpers ------------------------------------------------------------------

  private arcs(T, list) {
    const pos = [], idx = [];
    for (let i = 0; i < list.length; i++) {
      const s = list[i], base = pos.length / 3;
      const n = s.n || Math.max(2, Math.ceil(Math.abs(s.a1 - s.a0) * 20));
      for (let j = 0; j <= n; j++) {
        const a = s.a0 + (s.a1 - s.a0) * j / n, c = Math.cos(a), sn = Math.sin(a);
        pos.push(c * s.r0, sn * s.r0, 0, c * s.r1, sn * s.r1, 0);
      }
      for (let j = 0; j < n; j++) { const k = base + j * 2; idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); }
    }
    const g = new T.BufferGeometry();
    g.setAttribute('position', new T.Float32BufferAttribute(pos, 3));
    g.setIndex(idx);
    return g;
  }

  private paint(G, tr, rz, lit, sweep, t) {
    const TAU = G.TAU, c = tr.col, n = tr.n;
    for (let j = 0; j < n; j++) {
      const th = j / n * TAU + rz;
      const rel = ((th - Math.PI / 2) % TAU + TAU) % TAU;
      const fromTop = rel > Math.PI ? TAU - rel : rel;
      let on = lit > 0.03 && fromTop < lit * Math.PI;
      let sw = Math.cos(th - t * 3); sw = sw > 0 ? Math.pow(sw, 8) : 0;
      if (sw * sweep > 0.35) on = true;
      const r = on ? G.acc.r : 0.42, g = on ? G.acc.g : 0.43, b = on ? G.acc.b : 0.46;
      for (let k = 0; k < 4; k++) { const o = (j * 4 + k) * 3; c[o] = r; c[o + 1] = g; c[o + 2] = b; }
    }
    tr.geo.attributes.color.needsUpdate = true;
  }

  private init(pixelRatio: number): boolean {
    const T = THREE, cv = this.canvas;
    let renderer;
    try { renderer = new T.WebGLRenderer({ canvas: cv, antialias: true, alpha: false }); } catch (e) { return false; }
    renderer.setPixelRatio(Math.min(Math.max(pixelRatio, 0.5), 2));
    renderer.setSize(W, H, false);
    const TAU = Math.PI * 2;
    const add = { transparent: true, blending: T.AdditiveBlending, depthWrite: false, side: T.DoubleSide };
    const G: any = {
      T, renderer, W, H, TAU, add, accent: '', word: null,
      camera: new T.PerspectiveCamera(30, W / H, 0.1, 100),
      accMats: [], accUni: [], acc: new T.Color('#FF3D6E'), whiteC: new T.Color('#F2F4F7'),
      uPx: { value: 600 }, v3: new T.Vector3(), q: new T.Quaternion(), Z: new T.Vector3(0, 0, 1), cur: this.inputs.look, to: null, swap: 0,
    };
    G.camera.position.set(0, 0, (H / 125) / (2 * Math.tan(15 * Math.PI / 180)));
    const bg = document.createElement('canvas'); bg.width = 480; bg.height = 300;
    const b = bg.getContext('2d');
    b.fillStyle = '#05070B'; b.fillRect(0, 0, 480, 300);
    b.translate(240, 144); b.scale(221, 156);
    const gr = b.createRadialGradient(0, 0, 0, 0, 0, 1);
    gr.addColorStop(0, '#0E1A2E'); gr.addColorStop(1, '#05070B');
    b.fillStyle = gr; b.beginPath(); b.arc(0, 0, 1, 0, TAU); b.fill();
    G.bg = new T.CanvasTexture(bg);
    G.bg.colorSpace = T.SRGBColorSpace; // the gradient is painted in sRGB, like the CSS one
    G.mix = (a, b2, k) => a + (b2 - a) * k;
    G.VS = 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }';
    G.FS_RING = [
      'uniform vec3 uColor; uniform float uGlow; uniform float uWidth; uniform float uSize; uniform float uR; uniform float uFill; varying vec2 vUv;',
      'void main(){',
      '  vec2 p = (vUv - 0.5) * uSize;',
      '  float len = length(p);',
      '  float d = mix(abs(len - uR), max(len - uR, 0.0), uFill);',
      '  float core = 1.0 - smoothstep(uWidth * 0.6, uWidth, d);',
      '  float halo = exp(-d * d / (0.004 + 0.03 * uGlow)) * (0.18 + 0.5 * uGlow) + exp(-d * 9.0) * 0.1 * uGlow;',
      '  float hot = 1.0 - smoothstep(0.0, uWidth * 0.55, d);',
      '  float edge = 1.0 - smoothstep(uSize * 0.42, uSize * 0.495, len);',
      '  vec3 col = uColor * (core * 0.9 + halo) + vec3(1.0) * hot * 0.8;',
      '  gl_FragColor = vec4(col * edge, 1.0);',
      '}',
    ].join('\n');
    G.FS_CORONA = [
      'uniform vec3 uColor; uniform float uGlow; uniform float uTime; uniform float uSize; uniform float uR; varying vec2 vUv;',
      'void main(){',
      '  vec2 p = (vUv - 0.5) * uSize;',
      '  float len = length(p);',
      '  float d = len - uR;',
      '  float a = atan(p.y, p.x);',
      '  float rays = 0.62 + 0.38 * sin(a * 7.0 + uTime * 0.35) * sin(a * 13.0 - uTime * 0.22 + 1.7);',
      '  float mask = smoothstep(-0.004, 0.004, d);',
      '  float fall = max(2.2, 6.5 - 3.0 * uGlow);',
      '  float halo = exp(-max(d, 0.0) * fall) * (0.22 + 0.6 * uGlow) * rays;',
      '  float rim = exp(-(d - 0.008) * (d - 0.008) / 0.0003) * (0.7 + 0.5 * uGlow);',
      '  float edge = 1.0 - smoothstep(uSize * 0.42, uSize * 0.495, len);',
      '  vec3 col = (uColor * (halo + rim * 0.6) + vec3(1.0) * rim * 0.7) * mask;',
      '  gl_FragColor = vec4(col * edge, 1.0);',
      '}',
    ].join('\n');
    const VS_PT = 'attribute vec3 aCol; attribute float aSize; uniform float uPx; uniform float uS; varying vec3 vCol; void main(){ vCol = aCol; vec4 mv = modelViewMatrix * vec4(position, 1.0); gl_PointSize = max(1.5, aSize * uS * uPx / -mv.z); gl_Position = projectionMatrix * mv; }';
    const FS_PT = 'varying vec3 vCol; void main(){ float d = length(gl_PointCoord - 0.5) * 2.0; float core = 1.0 - smoothstep(0.2, 0.34, d); float halo = pow(max(0.0, 1.0 - d), 2.2); gl_FragColor = vec4(vCol * (core + halo * 0.55), 1.0); }';
    G.mat = (color, opacity, isAcc, depth) => {
      const m = new T.MeshBasicMaterial(Object.assign({ color, opacity, depthTest: !!depth }, add));
      if (isAcc) G.accMats.push(m);
      return m;
    };
    G.ring = (r, w, a0, a1, n) => ({ r0: r - w / 2, r1: r + w / 2, a0, a1, n });
    G.arcs = (list) => this.arcs(T, list);
    G.mesh = (parent, geo, material, order) => { const m = new T.Mesh(geo, material); if (order) m.renderOrder = order; parent.add(m); return m; };
    G.circle = (parent, r, w, material) => G.mesh(parent, G.arcs([G.ring(r, w, 0, TAU, 96)]), material);
    G.glow = (parent, size, r, fill) => {
      const m = new T.ShaderMaterial(Object.assign({ uniforms: { uColor: { value: new T.Color('#FF3D6E') }, uGlow: { value: 0.5 }, uWidth: { value: 0.018 }, uSize: { value: size }, uR: { value: r }, uFill: { value: fill ? 1 : 0 } }, vertexShader: G.VS, fragmentShader: G.FS_RING, depthTest: false }, add));
      G.accUni.push(m.uniforms.uColor);
      G.mesh(parent, new T.PlaneGeometry(size, size), m);
      return m;
    };
    G.stars = (V, parent, n, depth) => {
      const geo = new T.BufferGeometry();
      const S: any = { n, pos: new Float32Array(n * 3), col: new Float32Array(n * 3), size: new Float32Array(n), geo };
      geo.setAttribute('position', new T.BufferAttribute(S.pos, 3));
      geo.setAttribute('aCol', new T.BufferAttribute(S.col, 3));
      geo.setAttribute('aSize', new T.BufferAttribute(S.size, 1));
      S.mat = new T.ShaderMaterial(Object.assign({ uniforms: { uPx: G.uPx, uS: { value: 1 } }, vertexShader: VS_PT, fragmentShader: FS_PT, depthTest: !!depth }, add));
      const pts = new T.Points(geo, S.mat);
      pts.frustumCulled = false;
      parent.add(pts);
      S.set = (i, x, y, z, c, br, size) => { const o = i * 3; S.pos[o] = x; S.pos[o + 1] = y; S.pos[o + 2] = z; S.col[o] = c.r * br; S.col[o + 1] = c.g * br; S.col[o + 2] = c.b * br; S.size[i] = size; };
      S.flush = () => { geo.attributes.position.needsUpdate = true; geo.attributes.aCol.needsUpdate = true; geo.attributes.aSize.needsUpdate = true; };
      V.stars.push(S);
      return S;
    };
    G.ticks = (parent, n, r0, len, lenLong, every, depth) => {
      const list = [];
      for (let j = 0; j < n; j++) { const th = j / n * TAU; list.push({ r0, r1: r0 + (j % every === 0 ? lenLong : len), a0: th - 0.0045, a1: th + 0.0045, n: 1 }); }
      const geo = G.arcs(list), col = new Float32Array(n * 12);
      geo.setAttribute('color', new T.BufferAttribute(col, 3));
      const mesh = G.mesh(parent, geo, new T.MeshBasicMaterial(Object.assign({ vertexColors: true, depthTest: !!depth }, add)));
      return { geo, col, n, mesh };
    };
    G.rig = () => { const scene = new T.Scene(), pivot = new T.Group(), rig = new T.Group(); pivot.add(rig); scene.add(pivot); return { scene, pivot, rig, stars: [], fit: 1 }; };
    const eclipse = this.eclipse(G);
    G.looks = { reticle: this.reticle(G), armillary: this.armillary(G), eclipse, constellation: this.constellation(G), galaxy: this.galaxy(G) };
    for (const k in G.looks) G.looks[k].scene.background = G.bg;
    if (!G.looks[G.cur]) G.cur = 'reticle';
    this.G = G;
    return true;
  }

  // --- the five looks ----------------------------------------------------------------------

  private reticle(G) {
    const T = G.T, TAU = G.TAU, V = G.rig(), white = 0xF2F4F7, mix = G.mix;
    V.fit = 0.9;
    V.layers = [];
    const layer = (z, spin, twist, tx, ty) => { const g = new T.Group(); V.rig.add(g); const L = { g, z, spin, twist, tx, ty, angle: 0, rz: 0 }; V.layers.push(L); return L; };
    const L0 = layer(-2.0, 0.15, 0.8, 0.10, -0.12);
    V.dial = G.ticks(L0.g, 96, 1.4, 0.05, 0.1, 8);
    const marks = [];
    for (let j = 0; j < 4; j++) marks.push({ r0: 1.32, r1: 1.56, a0: j * TAU / 4 - 0.005, a1: j * TAU / 4 + 0.005, n: 1 });
    G.mesh(L0.g, G.arcs(marks), G.mat(white, 0.6));
    const L1 = layer(-1.2, -0.22, -1.2, -0.14, 0.08);
    G.mesh(L1.g, G.arcs([[0, 0.9], [1.25, 0.35], [1.9, 1.2], [3.5, 0.55], [4.4, 1.35]].map((s) => G.ring(1.24, 0.026, s[0], s[0] + s[1]))), G.mat(0xffffff, 0.8, true));
    const L2 = layer(-0.4, 0.3, 1.5, 0.08, 0.14);
    const dashes = [];
    for (let j = 0; j < 64; j++) dashes.push(G.ring(1.11, 0.012, j / 64 * TAU, (j + 0.45) / 64 * TAU, 2));
    G.mesh(L2.g, G.arcs(dashes), G.mat(white, 0.55));
    const L3 = layer(0.4, 0, 0, 0, 0);
    V.glowMat = G.glow(L3.g, 3.6, 1, false);
    G.circle(L3.g, 0.93, 0.011, G.mat(0xffffff, 0.55, true));
    const L4 = layer(1.2, 0.5, -1.0, -0.10, -0.10);
    const inner = [];
    for (let j = 0; j < 4; j++) inner.push(G.ring(0.86, 0.028, j * TAU / 4, j * TAU / 4 + 1.35));
    G.mesh(L4.g, G.arcs(inner), G.mat(white, 0.8));
    const L5 = layer(2.0, 0, 0, 0.06, 0.05);
    G.mesh(L5.g, new T.CircleGeometry(0.72, 64), new T.MeshBasicMaterial({ color: 0x080A10, transparent: true, opacity: 0.55, depthTest: false, depthWrite: false, side: T.DoubleSide }), 1);
    G.mesh(L5.g, G.arcs([G.ring(0.74, 0.02, 0.35, 2.79), G.ring(0.74, 0.02, 3.49, 5.93)]), G.mat(white, 0.7), 2);
    V.name = G.mesh(L5.g, new T.PlaneGeometry(1.76, 0.55), new T.MeshBasicMaterial(Object.assign({ map: G.nameTex, depthTest: false }, G.add)), 3);
    V.scanMat = G.mat(white, 0);
    V.scan = G.mesh(L5.g, new T.PlaneGeometry(1.3, 0.014), V.scanMat, 3);
    const axGeo = new T.CylinderGeometry(0.007, 0.007, 6.6, 6);
    axGeo.rotateX(Math.PI / 2);
    V.axisMat = G.mat(0xffffff, 0, true);
    V.axis = G.mesh(V.rig, axGeo, V.axisMat);
    V.sp = G.stars(V, V.rig, 140);
    V.sparks = []; V.acc = 0;
    V.update = (c) => {
      const p = c.p, e = c.e, t = c.t, dtp = c.R ? 0 : c.dt;
      V.rig.rotation.set(
        mix(0.16 * Math.sin(t * 0.6) * p.wobK, 0.42 + 0.05 * Math.sin(t * 0.5), e),
        mix(0.2 * Math.cos(t * 0.45) * p.wobK, -0.96 + 0.12 * Math.sin(t * 0.33), e),
        mix(0, 0.06 * Math.sin(t * 0.27), e),
      );
      for (let i = 0; i < V.layers.length; i++) {
        const L = V.layers[i];
        L.angle += dtp * L.spin * p.spinK;
        L.rz = L.angle + L.twist * e;
        L.g.position.z = L.z * e;
        L.g.rotation.set(L.tx * e, L.ty * e, L.rz);
      }
      this.paint(G, V.dial, V.layers[0].rz, p.lit, p.sweep, t);
      V.glowMat.uniforms.uGlow.value = p.glow;
      V.glowMat.uniforms.uWidth.value = 0.018 + 0.006 * p.glow + p.pulse * 0.01;
      const rv = p.reveal;
      V.name.visible = rv > 0.01;
      V.name.scale.y = Math.max(rv, 0.001);
      G.nameTex.repeat.set(1, Math.max(rv, 0.001));
      G.nameTex.offset.set(0, (1 - rv) / 2);
      V.scan.visible = c.want === 1 && rv < 0.98;
      V.scanMat.opacity = (1 - rv) * 0.9;
      V.axis.visible = e > 0.01;
      V.axisMat.opacity = e * 0.8;
      const sp = V.sparks, N = V.sp.n;
      if (c.R) sp.length = 0;
      else {
        V.acc = Math.min(8, V.acc + dtp * (6 + p.lit * 30 + p.sweep * 14 + p.pulse * 70) * (1 - p.dim * 0.85));
        while (V.acc >= 1) {
          V.acc -= 1;
          if (sp.length < N) sp.push({ a: Math.random() * TAU, r: 0.98 + Math.random() * 0.5, v: 0.12 + Math.random() * 0.45, w: (Math.random() - 0.5) * 0.4, z: (Math.random() - 0.5) * 0.3, age: 0, life: 0.7 + Math.random() * 1.4, hot: Math.random() < 0.55 });
        }
        for (let i = sp.length - 1; i >= 0; i--) {
          const q = sp[i];
          q.age += dtp; q.r += q.v * dtp; q.a += q.w * dtp;
          if (q.age >= q.life || q.r > 2.1) sp.splice(i, 1);
        }
      }
      const zM = 0.4 * e;
      for (let i = 0; i < N; i++) {
        const q = sp[i];
        if (!q) { V.sp.set(i, 0, 0, 0, G.whiteC, 0, 0.001); continue; }
        V.sp.set(i, Math.cos(q.a) * q.r, Math.sin(q.a) * q.r, zM + q.z, q.hot ? G.acc : G.whiteC, (1 - q.age / q.life) * (0.6 + 0.4 * Math.sin(q.age * 25 + q.a * 7)), 0.05);
      }
      V.sp.flush();
    };
    return V;
  }

  private armillary(G) {
    const T = G.T, TAU = G.TAU, V = G.rig(), white = 0xF2F4F7, mix = G.mix;
    V.fit = 0.95;
    const mk = (ax, ang, tumble, spin) => { const g = new T.Group(); V.rig.add(g); return { g, ax0: ax, ang, tumble, spin, rot: 0, axis: new T.Vector3(1, 0, 0) }; };
    V.r = [mk(1.57, 1.2, 0.25, 0.12), mk(0, 1.05, -0.2, -0.25), mk(0.8, 0.9, 0.3, 0.35), mk(2.4, 1.05, -0.35, 0.6)];
    V.dial = G.ticks(V.r[0].g, 72, 1.36, 0.05, 0.1, 6);
    G.circle(V.r[0].g, 1.33, 0.011, G.mat(white, 0.45));
    V.eq = G.glow(V.r[1].g, 3.2, 1.14, false);
    const ecl = [];
    for (let j = 0; j < 48; j++) ecl.push(G.ring(0.96, 0.012, j / 48 * TAU, (j + 0.45) / 48 * TAU, 2));
    for (let j = 0; j < 12; j++) ecl.push({ r0: 0.96, r1: 1.03, a0: j / 12 * TAU - 0.006, a1: j / 12 * TAU + 0.006, n: 1 });
    G.mesh(V.r[2].g, G.arcs(ecl), G.mat(white, 0.55));
    G.mesh(V.r[3].g, G.arcs([0, 1, 2].map((j) => G.ring(0.74, 0.03, j * TAU / 3, j * TAU / 3 + 1.75))), G.mat(white, 0.85));
    G.mesh(V.rig, new T.PlaneGeometry(0.009, 3.3), G.mat(white, 0.3));
    V.core = G.glow(V.pivot, 0.9, 0.035, true);
    const L = 0.26, h = 0.012, sg = new T.BufferGeometry();
    sg.setAttribute('position', new T.Float32BufferAttribute([-L, 0, 0, 0, h, 0, L, 0, 0, 0, -h, 0, 0, -L, 0, h, 0, 0, 0, L, 0, -h, 0, 0], 3));
    sg.setIndex([0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7]);
    V.rayMat = G.mat(white, 0.8);
    V.rays = G.mesh(V.pivot, sg, V.rayMat);
    V.update = (c) => {
      const p = c.p, e = c.e, t = c.t;
      V.rig.rotation.set(mix(0.14 * Math.sin(t * 0.6), 0.25, e), mix(0.18 * Math.cos(t * 0.45), 0.5 * Math.sin(t * 0.25), e), 0);
      for (let i = 0; i < V.r.length; i++) {
        const o = V.r[i], a = o.ax0 + t * o.tumble * 0.4;
        if (!c.R) o.rot += c.dt * o.spin * p.spinK;
        o.axis.set(Math.cos(a), Math.sin(a), 0);
        o.g.quaternion.setFromAxisAngle(o.axis, o.ang * e).multiply(G.q.setFromAxisAngle(G.Z, o.rot));
      }
      this.paint(G, V.dial, V.r[0].rot, p.lit, p.sweep, t);
      V.eq.uniforms.uGlow.value = p.glow;
      V.core.uniforms.uGlow.value = p.glow + p.pulse * 0.6;
      const k = 1 + p.pulse * 1.3 + 0.08 * Math.sin(t * 2.2);
      V.rays.scale.set(k, k, 1);
      V.rayMat.opacity = 0.55 + p.glow * 0.3;
    };
    return V;
  }

  private eclipse(G) {
    const T = G.T, TAU = G.TAU, V = G.rig(), white = 0xF2F4F7, mix = G.mix, rnd = rng(11);
    V.fit = 0.92;
    V.corona = new T.ShaderMaterial(Object.assign({ uniforms: { uColor: { value: new T.Color('#FF3D6E') }, uGlow: { value: 0.5 }, uTime: { value: 0 }, uSize: { value: 4.4 }, uR: { value: 0.805 } }, vertexShader: G.VS, fragmentShader: G.FS_CORONA, depthTest: false }, G.add));
    G.accUni.push(V.corona.uniforms.uColor);
    G.mesh(V.pivot, new T.PlaneGeometry(4.4, 4.4), V.corona);
    V.pivot.add(new T.Mesh(new T.SphereGeometry(0.8, 48, 32), new T.MeshBasicMaterial({ color: 0x05060A })));
    G.circle(V.rig, 1.16, 0.011, G.mat(white, 0.5, false, true));
    V.dial = G.ticks(V.rig, 72, 1.23, 0.05, 0.1, 6, true);
    V.outer = G.mesh(V.rig, G.arcs([[0.2, 1.6], [2.3, 1.5], [4.3, 1.6]].map((s) => G.ring(1.44, 0.022, s[0], s[0] + s[1]))), G.mat(0xffffff, 0.8, true, true));
    V.dust = G.stars(V, V.rig, 46, true);
    V.dd = [];
    for (let i = 0; i < 46; i++) { const r = 1.18 + rnd() * 0.3; V.dd.push({ r, a: rnd() * TAU, w: 0.35 / Math.pow(r, 1.5), z: (rnd() - 0.5) * 0.03, b: 0.4 + rnd() * 0.6, hot: rnd() < 0.35, s: 0.07 + rnd() * 0.07 }); }
    V.bead = G.stars(V, V.pivot, 1);
    // The name texture is shared by every look; it is created here because eclipse is built first.
    G.nameCv = document.createElement('canvas'); G.nameCv.width = 1024; G.nameCv.height = 320;
    G.nameTex = new T.CanvasTexture(G.nameCv);
    V.name = G.mesh(V.pivot, new T.PlaneGeometry(1.5, 0.47), new T.MeshBasicMaterial(Object.assign({ map: G.nameTex, depthTest: false }, G.add)), 5);
    V.scanMat = G.mat(white, 0);
    V.scan = G.mesh(V.pivot, new T.PlaneGeometry(1.1, 0.014), V.scanMat, 5);
    V.spin = 0; V.beadA = 0.9;
    V.update = (c) => {
      const p = c.p, e = c.e, t = c.t;
      V.rig.rotation.set(mix(0.12 * Math.sin(t * 0.6), -1.22 + 0.04 * Math.sin(t * 0.4), e), mix(0.14 * Math.cos(t * 0.45), 0, e), 0.38 * e);
      if (!c.R) { V.spin += c.dt * 0.12 * p.spinK; V.outer.rotation.z -= c.dt * 0.2 * p.spinK; V.beadA += c.dt * (0.12 + p.sweep * 4.5); }
      V.dial.mesh.rotation.z = V.spin;
      this.paint(G, V.dial, V.spin, p.lit, p.sweep, t);
      for (let i = 0; i < V.dd.length; i++) {
        const q = V.dd[i];
        if (!c.R) q.a += c.dt * q.w * p.spinK;
        V.dust.set(i, Math.cos(q.a) * q.r, Math.sin(q.a) * q.r, q.z, q.hot ? G.acc : G.whiteC, q.b * (0.7 + 0.3 * Math.sin(t * 3 + i)), q.s);
      }
      V.dust.flush();
      V.corona.uniforms.uGlow.value = p.glow + p.pulse * 0.7;
      V.corona.uniforms.uTime.value = t;
      V.bead.set(0, Math.cos(V.beadA) * 0.82, Math.sin(V.beadA) * 0.82, 0, G.whiteC, 1, 0.42 + p.sweep * 0.25 + p.pulse * 0.3);
      V.bead.flush();
      const rv = p.reveal;
      V.name.visible = rv > 0.01;
      V.name.scale.y = Math.max(rv, 0.001);
      G.nameTex.repeat.set(1, Math.max(rv, 0.001));
      G.nameTex.offset.set(0, (1 - rv) / 2);
      V.scan.visible = c.want === 1 && rv < 0.98;
      V.scanMat.opacity = (1 - rv) * 0.9;
    };
    return V;
  }

  private constellation(G) {
    const T = G.T, TAU = G.TAU, V = G.rig(), mix = G.mix, rnd = rng(7), N = 14, F = 48;
    V.fit = 0.95;
    V.halo = G.glow(V.rig, 3.2, 1.22, false);
    V.main = []; V.field = [];
    for (let i = 0; i < N; i++) {
      const th = i / N * TAU + Math.PI / 2, lat = 0.5 * Math.sin(3 * th + 0.6) + (rnd() - 0.5) * 0.3, lon = th + (rnd() - 0.5) * 0.2;
      V.main.push({ ring: [Math.cos(th) * 1.02, Math.sin(th) * 1.02, 0], open: [1.2 * Math.cos(lat) * Math.cos(lon), 1.2 * Math.cos(lat) * Math.sin(lon), 1.2 * Math.sin(lat)], k: rnd(), f: 1.5 + rnd() * 2.5, s: 0.2 + rnd() * 0.14 });
    }
    for (let j = 0; j < F; j++) {
      const th = j / F * TAU + Math.PI / 2, u = rnd() * 2 - 1, lon = rnd() * TAU, rr = Math.sqrt(1 - u * u);
      V.field.push({ th, ring: [Math.cos(th) * 1.42, Math.sin(th) * 1.42, 0], open: [1.45 * rr * Math.cos(lon), 1.45 * rr * Math.sin(lon), 1.45 * u], k: rnd(), f: 1.5 + rnd() * 2.5, s: 0.07 + rnd() * 0.05 });
    }
    V.pts = G.stars(V, V.pivot, N + F);
    V.edges = [];
    for (let i = 0; i < N; i++) V.edges.push([i, (i + 1) % N, 0.55]);
    for (let i = 0; i < N; i += 2) V.edges.push([i, (i + 4) % N, 0.22]);
    const E = V.edges.length, idx = [];
    V.lp = new Float32Array(E * 12); V.lc = new Float32Array(E * 12);
    for (let k = 0; k < E; k++) { const b = k * 4; idx.push(b, b + 1, b + 2, b + 1, b + 3, b + 2); }
    V.lg = new T.BufferGeometry();
    V.lg.setAttribute('position', new T.BufferAttribute(V.lp, 3));
    V.lg.setAttribute('color', new T.BufferAttribute(V.lc, 3));
    V.lg.setIndex(idx);
    const lm = G.mesh(V.pivot, V.lg, new T.MeshBasicMaterial(Object.assign({ vertexColors: true, depthTest: false }, G.add)));
    lm.frustumCulled = false;
    V.phi = 0;
    V.update = (c) => {
      const p = c.p, e = c.e, t = c.t, P = V.pts.pos;
      if (!c.R) V.phi += c.dt * 0.12 * p.spinK;
      const tilt = mix(0.12 * Math.sin(t * 0.6), -0.95, e), ct = Math.cos(tilt), stn = Math.sin(tilt), cp = Math.cos(V.phi), sp = Math.sin(V.phi);
      V.rig.rotation.set(tilt, 0, V.phi);
      V.halo.uniforms.uGlow.value = 0.1 + p.glow * 0.45;
      const sig = (t * 7) % N;
      const place = (o, i, col, br, size) => {
        const ei = Math.pow(e, 0.6 + 0.9 * o.k);
        const x = mix(o.ring[0], o.open[0], ei), y = mix(o.ring[1], o.open[1], ei), z = mix(o.ring[2], o.open[2], ei);
        const x1 = x * cp - y * sp, y1 = x * sp + y * cp;
        V.pts.set(i, x1, y1 * ct - z * stn, y1 * stn + z * ct, col, br, size);
      };
      for (let i = 0; i < N; i++) {
        const o = V.main[i];
        let ds = Math.abs(i - sig); ds = Math.min(ds, N - ds);
        const hit = p.sweep * Math.max(0, 1 - ds / 1.5);
        const tw = 0.8 + 0.2 * Math.sin(t * o.f + i);
        place(o, i, hit > 0.3 ? G.acc : G.whiteC, Math.min(1.5, tw * (0.85 + p.pulse * 0.5) + hit), o.s * (1 + p.pulse * 0.5 + hit * 0.6));
      }
      for (let j = 0; j < F; j++) {
        const o = V.field[j];
        const rel = ((o.th + V.phi - Math.PI / 2) % TAU + TAU) % TAU, fromTop = rel > Math.PI ? TAU - rel : rel;
        const on = p.lit > 0.03 && fromTop < p.lit * Math.PI;
        place(o, N + j, on ? G.acc : G.whiteC, on ? 1 : 0.7 * (0.55 + 0.25 * Math.sin(t * o.f + j)) + 0.25, o.s * (on ? 1.5 : 1));
      }
      V.pts.flush();
      for (let k = 0; k < E; k++) {
        const ed = V.edges[k], a = ed[0] * 3, b = ed[1] * 3, o = k * 12, loop = k < N;
        const dx = P[b] - P[a], dy = P[b + 1] - P[a + 1], Lh = Math.hypot(dx, dy) || 1, nx = -dy / Lh * 0.0058, ny = dx / Lh * 0.0058;
        V.lp[o] = P[a] + nx; V.lp[o + 1] = P[a + 1] + ny; V.lp[o + 2] = P[a + 2];
        V.lp[o + 3] = P[a] - nx; V.lp[o + 4] = P[a + 1] - ny; V.lp[o + 5] = P[a + 2];
        V.lp[o + 6] = P[b] + nx; V.lp[o + 7] = P[b + 1] + ny; V.lp[o + 8] = P[b + 2];
        V.lp[o + 9] = P[b] - nx; V.lp[o + 10] = P[b + 1] - ny; V.lp[o + 11] = P[b + 2];
        let ds = 99;
        if (loop) { ds = Math.abs(ed[0] + 0.5 - sig); ds = Math.min(ds, N - ds); }
        const hit = p.sweep * Math.max(0, 1 - ds / 1.5);
        const col = (hit > 0.3 || (!loop && p.pulse > 0.25)) ? G.acc : G.whiteC;
        const br = Math.min(1, ed[2] + (loop ? 0 : p.pulse * 0.6) + hit);
        for (let v = 0; v < 4; v++) { V.lc[o + v * 3] = col.r * br; V.lc[o + v * 3 + 1] = col.g * br; V.lc[o + v * 3 + 2] = col.b * br; }
      }
      V.lg.attributes.position.needsUpdate = true;
      V.lg.attributes.color.needsUpdate = true;
    };
    return V;
  }

  private galaxy(G) {
    const T = G.T, TAU = G.TAU, V = G.rig(), white = 0xF2F4F7, mix = G.mix, rnd = rng(21), N = 720, RR = [0.5, 0.86, 1.22], spd = [0.3, -0.2, 0.12];
    V.fit = 0.98;
    V.s = [];
    for (let i = 0; i < N; i++) {
      const r = 0.16 + 1.26 * Math.pow(rnd(), 0.75);
      const sprd = (rnd() + rnd() + rnd() - 1.5) * 0.5 * (1.1 - r * 0.35);
      const th = (i % 2) * Math.PI + 2.3 * Math.log(r / 0.16) + sprd;
      V.s.push({ r, th: ((th % TAU) + TAU) % TAU, thR: 0, z: (rnd() + rnd() - 1) * 0.07 * (1.3 - r * 0.6), k: r < 0.62 ? 0 : (r < 1.02 ? 1 : 2), b: 0.35 + rnd() * 0.65, hot: rnd() < 0.3, size: 0.04 + rnd() * 0.06, e: rnd(), jr: (rnd() - 0.5) * 0.014 });
    }
    for (let k = 0; k < 3; k++) {
      const L = V.s.filter((q) => q.k === k).sort((a, b) => a.th - b.th);
      for (let j = 0; j < L.length; j++) L[j].thR = j / L.length * TAU;
    }
    G.circle(V.rig, 1.46, 0.011, G.mat(white, 0.3));
    const marks = [];
    for (let j = 0; j < 4; j++) marks.push({ r0: 1.46, r1: 1.58, a0: j * TAU / 4 - 0.005, a1: j * TAU / 4 + 0.005, n: 1 });
    G.mesh(V.rig, G.arcs(marks), G.mat(white, 0.55));
    V.pts = G.stars(V, V.rig, N);
    V.core = G.glow(V.pivot, 1.2, 0.05, true);
    V.pat = 0; V.off = [0, 0, 0];
    V.update = (c) => {
      const p = c.p, e = c.e, t = c.t;
      V.rig.rotation.set(mix(0.12 * Math.sin(t * 0.6), -1.08 + 0.04 * Math.sin(t * 0.4), e), mix(0.14 * Math.cos(t * 0.45), 0, e), 0.3 * e);
      if (!c.R) {
        V.pat += c.dt * 0.18 * p.spinK;
        for (let k = 0; k < 3; k++) V.off[k] += c.dt * (spd[k] - 0.18) * p.spinK * (1 - e);
      }
      if (e > 0.985) for (let k = 0; k < 3; k++) V.off[k] = Math.atan2(Math.sin(V.off[k]), Math.cos(V.off[k]));
      for (let i = 0; i < N; i++) {
        const q = V.s[i], ei = Math.pow(e, 0.6 + 0.9 * q.e);
        const r = mix(RR[q.k] + q.jr, q.r, ei);
        const th = q.th + V.pat + (q.thR - q.th + V.off[q.k]) * (1 - ei);
        const rel = ((th - Math.PI / 2) % TAU + TAU) % TAU, fromTop = rel > Math.PI ? TAU - rel : rel;
        const on = p.lit > 0.03 && fromTop < p.lit * Math.PI;
        const wave = p.pulse * 1.4 * Math.max(0, Math.sin(r * 9 - t * 9));
        let sw = Math.cos(th - t * 3); sw = sw > 0 ? Math.pow(sw, 8) * p.sweep : 0;
        const br = on ? 1 : Math.min(1.4, q.b * (1 + wave) + sw * 0.8);
        V.pts.set(i, Math.cos(th) * r, Math.sin(th) * r, q.z * ei, (on || q.hot) ? G.acc : G.whiteC, br, q.size * mix(0.72, 1, ei) * (1 + wave * 0.3 + (on ? 0.4 : 0)));
      }
      V.pts.flush();
      V.core.uniforms.uGlow.value = p.glow * 0.9 + p.pulse * 0.7;
      V.core.uniforms.uR.value = mix(0.03, 0.06, e) * (1 + p.pulse * 0.4);
    };
    return V;
  }

  private paintName(G) {
    if (!G.nameCv) return;
    const c = G.nameCv, x = c.getContext('2d'), word = G.word || '';
    x.setTransform(1, 0, 0, 1, 0, 0);
    x.shadowBlur = 0;
    x.fillStyle = '#000000';
    x.fillRect(0, 0, c.width, c.height);
    if (word) {
      let fs = 150;
      if ('letterSpacing' in x) x.letterSpacing = '12px';
      x.font = '800 ' + fs + 'px Manrope, system-ui, sans-serif';
      const w = x.measureText(word).width;
      if (w > 860) { fs = Math.floor(fs * 860 / w); x.font = '800 ' + fs + 'px Manrope, system-ui, sans-serif'; }
      x.textAlign = 'center'; x.textBaseline = 'middle';
      x.setTransform(1, 0, -0.18, 1, 512, 160);
      x.shadowColor = G.accent; x.shadowBlur = 36;
      x.fillStyle = G.accent; x.fillText(word, 0, 6);
      x.shadowBlur = 14;
      x.fillStyle = '#F2F4F7'; x.fillText(word, 0, 6);
    }
    G.nameTex.needsUpdate = true;
  }

  // --- per frame ---------------------------------------------------------------------------

  private update(dt: number) {
    const G = this.G;
    if (!G) return;
    const p = this.p, t = this.t, R = this.reduced, mix = G.mix, inp = this.inputs, st = inp.vis;
    const ap = (cur, target, rate) => cur + (target - cur) * (R ? 1 : 1 - Math.exp(-rate * dt));
    const sm = (v) => { const x = Math.max(0, Math.min(1, v)); return x * x * (3 - 2 * x); };

    const accent = /^#[0-9a-fA-F]{6}$/.test(inp.accent || '') ? inp.accent : '#FF3D6E';
    const word = (inp.word ?? 'JARVIS').slice(0, 10);
    if (accent !== G.accent || word !== G.word) {
      G.accent = accent; G.word = word;
      G.acc.set(accent);
      G.accMats.forEach((m) => m.color.set(accent));
      G.accUni.forEach((u) => u.value.set(accent));
      this.paintName(G);
    }

    // The voice level from Python, with the board's fast attack and slow release.
    const raw = R ? 0.5 : Math.max(0, Math.min(1, inp.level || 0));
    p.env += (raw - p.env) * (raw > p.env ? 0.5 : 0.12);
    const env = p.env;
    const tg = { open: 1, dock: inp.dock ? 1 : 0, glow: 0.45, lit: 0, sweep: 0, spinK: 1, wobK: 1, pulse: 0, dim: 0 };
    if (st === 'listening') { tg.open = 0; tg.glow = 0.6 + env * 0.3; tg.lit = env; tg.spinK = 0.6; tg.wobK = 0.6; }
    if (st === 'thinking') { tg.open = 0; tg.glow = 0.7; tg.sweep = 1; tg.spinK = 5; tg.wobK = 1.2; }
    if (st === 'speaking') { tg.open = 0; tg.glow = 0.7 + env * 0.6; tg.spinK = 0.6; tg.wobK = 0.5; tg.pulse = env; }
    if (st === 'rest') { tg.open = 0; tg.glow = 0.5; tg.spinK = 0.6; tg.wobK = 0.7; }
    // Not on the board: muted holds closed and quiet; sleeping dims and nearly stops, and like rest
    // it opens up now and then (the idle play below).
    if (st === 'muted') { tg.open = 0; tg.glow = 0.22; tg.spinK = 0.25; tg.wobK = 0.3; tg.dim = 0.6; }
    if (st === 'sleeping') { tg.open = 0; tg.glow = 0.12; tg.spinK = 0.12; tg.wobK = 0.15; tg.dim = 1; }
    let openRate = 0;
    if ((st === 'rest' || st === 'sleeping') && !tg.dock && !R) {
      const b = this.burst;
      if (b.left > 0) {
        b.left -= dt;
        tg.open = b.amt;
        openRate = b.rate;
        if (b.left <= 0) b.wait = (st === 'sleeping' ? 8 : 6) + Math.random() * (st === 'sleeping' ? 16 : 12);
      } else if ((b.wait -= dt) <= 0) {
        b.left = 2.5 + Math.random() * 4.5;
        b.amt = 0.55 + Math.random() * 0.45;
        b.rate = 0.9 + Math.random() * 2.2;
        tg.spinK *= 1.6;
      }
      if (b.left > 0) { tg.spinK = Math.max(tg.spinK, 0.5 + b.amt * 0.6); tg.wobK = Math.max(tg.wobK, 0.6); }
    } else if (st !== 'idle') {
      this.burst.left = 0;
      this.burst.wait = Math.max(this.burst.wait, 3 + Math.random() * 4);
    }
    if (tg.dock) tg.open = 0;
    p.open = ap(p.open, tg.open, openRate || (tg.open > p.open ? 2.2 : 4.2));
    p.dock = ap(p.dock, tg.dock, 4.5);
    p.glow = ap(p.glow, tg.glow, 9);
    p.lit = ap(p.lit, tg.lit, 9);
    p.sweep = ap(p.sweep, tg.sweep, 9);
    p.spinK = ap(p.spinK, tg.spinK, 5);
    p.wobK = ap(p.wobK, tg.wobK, 5);
    p.pulse = ap(p.pulse, tg.pulse, 12);
    p.dim = ap(p.dim, tg.dim, 3);
    const want = p.open < 0.06 ? 1 : 0;
    p.reveal = ap(p.reveal, want, want ? 4.5 : 14);
    const e = sm(p.open), d = sm(p.dock);

    const look = inp.look;
    if (G.swap <= 0 && look !== G.cur && G.looks[look]) { G.to = look; G.swap = 1; }
    if (G.swap > 0) {
      G.swap -= R ? 1 : dt * 4.5;
      if (G.swap <= 0.5 && G.to && G.cur !== G.to) { G.cur = G.to; p.reveal = 0; }
      if (G.swap <= 0) { G.swap = 0; G.to = null; }
    }
    const V = G.looks[G.cur];

    const wx = (v) => (v - W / 2) / 125, wy = (v) => -(v - H / 2) / 125;
    V.update({ p, t, dt, e, R, want });
    const s = mix(mix(1, V.fit, e), 0.42, d) * (1 + p.pulse * 0.03) * (G.swap > 0 ? sm(Math.abs(G.swap * 2 - 1)) : 1);
    V.pivot.position.set(mix(wx(HOME[0]), wx(DOCK[0]), d), mix(wy(HOME[1]), wy(DOCK[1]), d), 0);
    V.pivot.scale.setScalar(Math.max(s, 0.0001));
    for (let k = 0; k < V.stars.length; k++) V.stars[k].mat.uniforms.uS.value = s;
    G.uPx.value = H * G.renderer.getPixelRatio() / (2 * Math.tan(15 * Math.PI / 180));
    G.renderer.toneMappingExposure = 1;
    this.canvas.style.opacity = String(1 - p.dim * 0.45);
    G.renderer.render(V.scene, G.camera);
  }
}
