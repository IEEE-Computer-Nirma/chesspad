// ChessPad 3D Arena — Three.js board mirroring the live/replayed position.
// Loaded as an ES module (see importmap in index.html). Exposes window.Arena3D.
import * as THREE from 'three';
import { OrbitControls } from './vendor/OrbitControls.js';

const FILES = 'abcdefgh';
const STORE_KEY = 'chesspad.arena3d.v1';
const CAM_Y = 10.2;
const CAM_Z = 12.6;

const sqPos = (sq) => new THREE.Vector3(FILES.indexOf(sq[0]) - 3.5, 0, 3.5 - (parseInt(sq[1], 10) - 1));
const easeInOut = (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
const easeOut = (t) => 1 - Math.pow(1 - t, 3);

function parseFen(fen) {
  const map = {};
  const rows = fen.split(' ')[0].split('/');
  for (let r = 0; r < 8; r++) {
    let c = 0;
    for (const ch of rows[r]) {
      if (ch >= '1' && ch <= '8') c += parseInt(ch, 10);
      else map[FILES[c++] + (8 - r)] = ch;
    }
  }
  return map;
}

/* ---------- low-poly piece geometry ---------- */
const PROFILES = {
  p: [[0, 0], [.34, 0], [.36, .07], [.3, .12], [.17, .3], [.15, .42], [.25, .46], [.25, .52], [.13, .56], [.2, .66], [.18, .76], [.09, .84], [0, .86]],
  r: [[0, 0], [.37, 0], [.39, .08], [.31, .14], [.24, .2], [.22, .62], [.33, .68], [.33, .88], [0, .88]],
  b: [[0, 0], [.37, 0], [.39, .08], [.3, .14], [.15, .3], [.13, .6], [.25, .66], [.2, .74], [.2, .82], [.13, .98], [.05, 1.08], [0, 1.1]],
  q: [[0, 0], [.39, 0], [.41, .08], [.33, .14], [.17, .34], [.15, .7], [.28, .78], [.2, .86], [.31, 1.0], [.27, 1.06], [0, 1.06]],
  k: [[0, 0], [.39, 0], [.41, .08], [.33, .14], [.18, .34], [.16, .72], [.29, .8], [.22, .9], [.27, 1.04], [0, 1.04]],
  n: [[0, 0], [.37, 0], [.39, .08], [.31, .14], [.29, .2], [0, .2]],
};

const GEO = {};
function lathe(type) {
  if (!GEO[type]) {
    GEO[type] = new THREE.LatheGeometry(PROFILES[type].map(([r, y]) => new THREE.Vector2(r, y)), 12);
  }
  return GEO[type];
}

function knightHead() {
  if (!GEO.knightHead) {
    const s = new THREE.Shape();
    s.moveTo(-0.26, 0.18);
    s.lineTo(0.26, 0.18);
    s.lineTo(0.2, 0.36);
    s.lineTo(0.14, 0.5);
    s.lineTo(0.34, 0.56);
    s.lineTo(0.38, 0.67);
    s.lineTo(0.22, 0.85);
    s.lineTo(0.14, 0.97);
    s.lineTo(0.04, 0.86);
    s.lineTo(-0.1, 0.92);
    s.lineTo(-0.2, 0.74);
    s.lineTo(-0.28, 0.44);
    s.closePath();
    const g = new THREE.ExtrudeGeometry(s, { depth: 0.32, bevelEnabled: false });
    g.translate(0, 0, -0.16);
    GEO.knightHead = g;
  }
  return GEO.knightHead;
}

const box = (w, h, d) => {
  const k = `box${w}_${h}_${d}`;
  return (GEO[k] ||= new THREE.BoxGeometry(w, h, d));
};

const ball = (r) => {
  const k = `ball${r}`;
  return (GEO[k] ||= new THREE.IcosahedronGeometry(r, 1));
};

class Arena3D {
  constructor() {
    this.ready = true;
    this.host = document.getElementById('arena3d-host');
    this.wrapper = this.host.parentElement;
    this.settings = this._loadSettings();
    this.inited = false;
    this.active = false;
    this.pieces = new Map();
    this.tweens = [];
    this.loop = null;
    this.flipped = false;
    this.prev = null;
    this.last = null;
    this.onSquareClick = null;
  }

  /* ----- settings ----- */
  _loadSettings() {
    const defaults = { quality: '2d', last3d: 'high', coords: true };
    try {
      const saved = JSON.parse(localStorage.getItem(STORE_KEY) || '{}');
      return { ...defaults, ...saved };
    } catch {
      return defaults;
    }
  }

  _saveSettings() {
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify(this.settings));
    } catch {
      /* ignore storage errors */
    }
  }

  /* ----- lazy three.js setup ----- */
  init() {
    if (this.inited) return;
    const canvasTest = document.createElement('canvas');
    if (!(canvasTest.getContext('webgl2') || canvasTest.getContext('webgl'))) {
      throw new Error('WebGL unavailable');
    }

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.05;
    this.host.appendChild(this.renderer.domElement);
    this.renderer.domElement.style.touchAction = 'none';

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100);
    this.camera.position.set(0, CAM_Y, CAM_Z);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enablePan = false;
    this.controls.minDistance = 9;
    this.controls.maxDistance = 26;
    this.controls.minPolarAngle = 0.2;
    this.controls.maxPolarAngle = 1.42;
    this.controls.target.set(0, 0.2, 0);
    this.controls.addEventListener('change', () => this.requestRender());
    this.controls.update();

    this._buildLights();
    this._buildBoard();
    this._buildLabels();
    this.markers = new THREE.Group();
    this.scene.add(this.markers);
    this.pieceRoot = new THREE.Group();
    this.scene.add(this.pieceRoot);

    this.matW = new THREE.MeshStandardMaterial({ color: 0xefe3cc, roughness: 0.55, metalness: 0.05, flatShading: true });
    this.matB = new THREE.MeshStandardMaterial({ color: 0x2b221d, roughness: 0.45, metalness: 0.12, flatShading: true });
    this.matDot = new THREE.MeshBasicMaterial({ color: 0x5fbf73, transparent: true, opacity: 0.85 });
    this.matRing = new THREE.MeshBasicMaterial({ color: 0xd9443f, transparent: true, opacity: 0.85 });

    this._bindPointer();
    this.ro = new ResizeObserver(() => this._resize());
    this.ro.observe(this.host);
    this.applyQuality();
    this.setCoords(this.settings.coords);
    this.inited = true;
    this._resize();
  }

  _buildLights() {
    this.scene.add(new THREE.HemisphereLight(0xfff1dc, 0x2a1a10, 0.85));
    this.sun = new THREE.DirectionalLight(0xffffff, 2.1);
    this.sun.position.set(6, 12, 6);
    this.sun.shadow.camera.left = -7;
    this.sun.shadow.camera.right = 7;
    this.sun.shadow.camera.top = 7;
    this.sun.shadow.camera.bottom = -7;
    this.sun.shadow.camera.near = 1;
    this.sun.shadow.camera.far = 30;
    this.sun.shadow.bias = -0.0005;
    this.scene.add(this.sun);
    const rim = new THREE.DirectionalLight(0xe8c9a5, 0.6);
    rim.position.set(-8, 5, -8);
    this.scene.add(rim);
  }

  _buildBoard() {
    const wood = new THREE.MeshStandardMaterial({ color: 0x3a2418, roughness: 0.7, flatShading: true });
    const trim = new THREE.MeshStandardMaterial({ color: 0x5a3a24, roughness: 0.6, flatShading: true });
    const plinth = new THREE.Mesh(
      new THREE.CylinderGeometry(8.2, 8.8, 0.5, 8),
      new THREE.MeshStandardMaterial({ color: 0x1c1310, roughness: 0.9, flatShading: true })
    );
    plinth.position.y = -0.8;
    plinth.receiveShadow = true;
    this.scene.add(plinth);

    const base = new THREE.Mesh(box(9.6, 0.4, 9.6), wood);
    base.position.y = -0.4;
    base.receiveShadow = true;
    base.castShadow = true;
    this.scene.add(base);

    const frame = new THREE.Mesh(box(9.0, 0.3, 9.0), trim);
    frame.position.y = -0.2;
    frame.receiveShadow = true;
    this.scene.add(frame);

    this.tiles = [];
    this.tileBySq = {};
    for (let f = 0; f < 8; f++) {
      for (let r = 1; r <= 8; r++) {
        const sq = FILES[f] + r;
        const light = (f + r) % 2 === 1;
        const baseColor = new THREE.Color(light ? 0xe6d6b4 : 0x8c6650);
        const m = new THREE.Mesh(
          box(1, 0.2, 1),
          new THREE.MeshStandardMaterial({ color: baseColor.clone(), roughness: 0.8 })
        );
        m.position.copy(sqPos(sq));
        m.position.y = -0.1;
        m.receiveShadow = true;
        m.userData = { sq, baseColor };
        this.scene.add(m);
        this.tiles.push(m);
        this.tileBySq[sq] = m;
      }
    }
  }

  _buildLabels() {
    this.labels = new THREE.Group();
    const mk = (text, x, z) => {
      const c = document.createElement('canvas');
      c.width = c.height = 64;
      const ctx = c.getContext('2d');
      ctx.fillStyle = '#e8c9a5';
      ctx.font = '600 40px sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(text, 32, 34);
      const tex = new THREE.CanvasTexture(c);
      tex.colorSpace = THREE.SRGBColorSpace;
      const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, opacity: 0.85 }));
      s.scale.set(0.55, 0.55, 1);
      s.position.set(x, 0.02, z);
      this.labels.add(s);
    };
    for (let i = 0; i < 8; i++) {
      mk(FILES[i], i - 3.5, 4.28);
      mk(String(i + 1), -4.28, 3.5 - i);
    }
    this.scene.add(this.labels);
  }

  /* ----- public settings API ----- */
  applyQuality() {
    if (!this.inited || !this.renderer) return;
    const high = this.settings.quality === 'high';
    this.renderer.setPixelRatio(high ? Math.min(window.devicePixelRatio || 1, 2) : 1);
    this.renderer.shadowMap.enabled = high;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.sun.castShadow = high;
    if (high) {
      this.sun.shadow.mapSize.set(2048, 2048);
    } else if (this.sun.shadow.map) {
      this.sun.shadow.map.dispose();
      this.sun.shadow.map = null;
    }
    this.scene.traverse((o) => {
      if (o.material) o.material.needsUpdate = true;
    });
    this._resize();
  }

  setCoords(on) {
    this.settings.coords = on;
    if (this.labels) this.labels.visible = on;
    this._saveSettings();
    this.requestRender();
  }

  resetCamera() {
    if (!this.inited) return;
    const z = this.flipped ? -CAM_Z : CAM_Z;
    this.camera.position.set(0, CAM_Y, z);
    this.controls.target.set(0, 0.2, 0);
    this.controls.update();
    this.requestRender();
  }

  setActive(on) {
    this.active = on;
    if (on) {
      this.init();
      this.applyQuality();
      if (this.last) this._apply(this.last, true);
      this._resize();
    } else if (this.loop) {
      cancelAnimationFrame(this.loop);
      this.loop = null;
    }
  }

  /* ----- sizing & render loop ----- */
  _resize() {
    if (!this.renderer) return;
    const w = this.host.clientWidth;
    const h = this.host.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.renderer.domElement.style.width = '100%';
    this.renderer.domElement.style.height = '100%';
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.requestRender();
  }

  requestRender() {
    if (!this.active || this.loop) return;
    this.loop = requestAnimationFrame((t) => this._frame(t));
  }

  _frame(now) {
    this.loop = null;
    if (!this.renderer || !this.active) return;
    this._stepTweens(now);
    this.renderer.render(this.scene, this.camera);
    if (this.tweens.length) this.requestRender();
  }

  /* ----- tweens ----- */
  addTween({ dur, delay = 0, ease = easeInOut, onUpdate, onDone }) {
    this.tweens.push({ start: performance.now(), dur, delay, ease, onUpdate, onDone });
    this.requestRender();
  }

  _stepTweens(now) {
    const keep = [];
    for (const tw of this.tweens) {
      const t = (now - tw.start - tw.delay) / tw.dur;
      if (t < 0) {
        keep.push(tw);
        continue;
      }
      if (t >= 1) {
        tw.onUpdate(1);
        if (tw.onDone) tw.onDone();
      } else {
        tw.onUpdate(tw.ease(t));
        keep.push(tw);
      }
    }
    this.tweens = keep;
  }

  _finishTweens() {
    const list = this.tweens;
    this.tweens = [];
    for (const tw of list) {
      tw.onUpdate(1);
      if (tw.onDone) tw.onDone();
    }
  }

  /* ----- pieces ----- */
  _makePiece(ch, sq) {
    const white = ch === ch.toUpperCase();
    const type = ch.toLowerCase();
    const mat = white ? this.matW : this.matB;
    const g = new THREE.Group();
    const add = (geo, x = 0, y = 0, z = 0) => {
      const m = new THREE.Mesh(geo, mat);
      m.position.set(x, y, z);
      m.castShadow = true;
      m.receiveShadow = true;
      g.add(m);
      return m;
    };
    add(lathe(type));
    if (type === 'r') {
      for (let i = 0; i < 4; i++) {
        const a = (i * Math.PI) / 2 + Math.PI / 4;
        const m = add(box(0.16, 0.14, 0.16), Math.cos(a) * 0.25, 0.94, Math.sin(a) * 0.25);
        m.rotation.y = -a;
      }
    } else if (type === 'q') {
      for (let i = 0; i < 6; i++) {
        const a = (i * Math.PI * 2) / 6;
        add(ball(0.065), Math.cos(a) * 0.27, 1.1, Math.sin(a) * 0.27);
      }
      add(ball(0.1), 0, 1.16, 0);
    } else if (type === 'k') {
      add(box(0.1, 0.34, 0.1), 0, 1.2, 0);
      add(box(0.28, 0.1, 0.1), 0, 1.25, 0);
    } else if (type === 'n') {
      const head = add(knightHead());
      head.rotation.y = white ? Math.PI / 2 : -Math.PI / 2;
    } else if (type === 'b') {
      add(ball(0.07), 0, 1.14, 0);
    }
    g.userData = { ch, sq, type };
    g.position.copy(sqPos(sq));
    this.pieceRoot.add(g);
    return g;
  }

  _removePiece(g) {
    this.pieceRoot.remove(g);
  }

  _clearPieces() {
    this._finishTweens();
    for (const g of this.pieces.values()) this._removePiece(g);
    this.pieces.clear();
  }

  _spawn(ch, sq, animate, delay = 0) {
    const g = this._makePiece(ch, sq);
    this.pieces.set(sq, g);
    if (animate) {
      g.scale.setScalar(0.01);
      this.addTween({ dur: 320, delay, ease: easeOut, onUpdate: (p) => g.scale.setScalar(0.01 + 0.99 * p) });
    }
    return g;
  }

  /* ----- applying a position ----- */
  update(payload) {
    this.last = payload;
    if (this.active && this.inited) this._apply(payload, false);
  }

  _apply(p, forceSnap) {
    this._finishTweens();
    if (this.flipped !== !!p.flipped) this._setFlipped(!!p.flipped, !forceSnap && !!this.prev);
    const newMap = parseFen(p.fen);
    const prev = this.prev;
    const sameMatch = prev && prev.matchId === p.matchId;
    const plyDelta = prev ? p.ply - prev.ply : 0;
    const fenSame = prev && prev.fenKey === p.fen.split(' ')[0] && !forceSnap;

    if (!fenSame) {
      const animate = !forceSnap && sameMatch && Math.abs(plyDelta) === 1;
      if (animate) this._diffAnimate(newMap, p.lastUci);
      else this._snap(newMap);
    }
    this._paintTiles(p);
    this._applyDefeat(p);
    this.prev = { matchId: p.matchId, ply: p.ply, fenKey: p.fen.split(' ')[0] };
    this.requestRender();
  }

  _snap(newMap) {
    this._clearPieces();
    for (const [sq, ch] of Object.entries(newMap)) this._spawn(ch, sq, false);
  }

  _diffAnimate(newMap, uci) {
    const old = this.pieces;
    const next = new Map();
    const keep = new Set();
    for (const [sq, ch] of Object.entries(newMap)) {
      const g = old.get(sq);
      if (g && g.userData.ch === ch) {
        keep.add(sq);
        next.set(sq, g);
      }
    }
    const oldLeft = [...old.keys()].filter((s) => !keep.has(s));
    const newLeft = Object.keys(newMap).filter((s) => !keep.has(s));
    const pairs = [];
    const pair = (f, t) => {
      oldLeft.splice(oldLeft.indexOf(f), 1);
      newLeft.splice(newLeft.indexOf(t), 1);
      pairs.push([f, t]);
    };
    if (uci) {
      const f = uci.slice(0, 2);
      const t = uci.slice(2, 4);
      if (oldLeft.includes(f) && newLeft.includes(t)) pair(f, t);
      else if (oldLeft.includes(t) && newLeft.includes(f)) pair(t, f);
    }
    for (const t of [...newLeft]) {
      let best = null;
      let bd = 1e9;
      for (const f of oldLeft) {
        if (old.get(f).userData.ch !== newMap[t]) continue;
        const d = sqPos(f).distanceTo(sqPos(t));
        if (d < bd) {
          bd = d;
          best = f;
        }
      }
      if (best) pair(best, t);
    }

    const dur = 560;
    for (const [f, t] of pairs) {
      const g = old.get(f);
      const from = sqPos(f);
      const to = sqPos(t);
      const arc = g.userData.type === 'n' ? 0.95 : 0.3;
      g.userData.sq = t;
      next.set(t, g);
      this.addTween({
        dur,
        onUpdate: (e) => {
          g.position.lerpVectors(from, to, e);
          g.position.y = Math.sin(Math.PI * e) * arc;
        },
        onDone: () => {
          g.position.copy(to);
          if (g.userData.ch !== newMap[t]) {
            this._removePiece(g);
            const ng = this._makePiece(newMap[t], t);
            this.pieces.set(t, ng);
            ng.scale.setScalar(0.01);
            this.addTween({ dur: 300, ease: easeOut, onUpdate: (p2) => ng.scale.setScalar(0.01 + 0.99 * p2) });
          }
        },
      });
    }
    for (const f of oldLeft) {
      const g = old.get(f);
      this.addTween({
        dur: 320,
        delay: dur * 0.5,
        ease: easeOut,
        onUpdate: (e) => {
          g.scale.setScalar(Math.max(0.01, 1 - e));
          g.position.y = -0.4 * e;
          g.rotation.z = 0.6 * e;
        },
        onDone: () => this._removePiece(g),
      });
    }
    this.pieces = next;
    for (const t of newLeft) this._spawn(newMap[t], t, true, dur);
  }

  _findKing(white) {
    for (const [sq, g] of this.pieces) {
      if (g.userData.ch === (white ? 'K' : 'k')) return { sq, g };
    }
    return null;
  }

  _applyDefeat(p) {
    for (const g of this.pieces.values()) {
      if (g.userData.toppled && !p.defeat) {
        g.rotation.z = 0;
        g.position.y = 0;
        g.userData.toppled = false;
      }
    }
    if (!p.defeat) return;
    const king = this._findKing(p.defeat.winner === 'black');
    if (king && !king.g.userData.toppled) {
      king.g.userData.toppled = true;
      const g = king.g;
      const animated = this.tweens.length > 0;
      this.addTween({
        dur: 700,
        delay: animated ? 650 : 100,
        ease: easeOut,
        onUpdate: (e) => {
          g.rotation.z = (-Math.PI / 2) * e;
          g.position.y = 0.33 * e;
        },
      });
    }
  }

  /* ----- highlights ----- */
  _paintTiles(p) {
    for (const t of this.tiles) t.material.color.copy(t.userData.baseColor);
    const tint = (sq, hex, a) => {
      const t = this.tileBySq[sq];
      if (t) t.material.color.lerp(new THREE.Color(hex), a);
    };
    if (p.lastUci) {
      tint(p.lastUci.slice(0, 2), 0xe0b94a, 0.5);
      tint(p.lastUci.slice(2, 4), 0xe0b94a, 0.65);
    }
    if (p.inCheck) {
      const king = this._findKing(p.turn === 'white');
      if (king) tint(king.sq, 0xd9443f, 0.8);
    }
    if (p.selected) tint(p.selected, 0x5fbf73, 0.6);

    while (this.markers.children.length) this.markers.remove(this.markers.children[0]);
    for (const sq of p.targets || []) {
      const capture = this.pieces.has(sq);
      const geo = capture
        ? (GEO.ring ||= new THREE.RingGeometry(0.34, 0.46, 20))
        : (GEO.dot ||= new THREE.CircleGeometry(0.16, 16));
      const m = new THREE.Mesh(geo, capture ? this.matRing : this.matDot);
      m.rotation.x = -Math.PI / 2;
      m.position.copy(sqPos(sq));
      m.position.y = 0.02;
      this.markers.add(m);
    }
  }

  /* ----- camera flip ----- */
  _setFlipped(f, animate) {
    this.flipped = f;
    if (!this.camera) return;
    if (animate) {
      const start = this.camera.position.clone();
      this.addTween({
        dur: 600,
        onUpdate: (e) => {
          const a = Math.PI * e;
          const c = Math.cos(a);
          const s = Math.sin(a);
          this.camera.position.set(start.x * c + start.z * s, start.y, -start.x * s + start.z * c);
          this.controls.update();
        },
      });
    } else {
      this.camera.position.set(0, CAM_Y, f ? -CAM_Z : CAM_Z);
      this.controls.target.set(0, 0.2, 0);
      this.controls.update();
    }
    this.labels.rotation.y = f ? Math.PI : 0;
  }

  /* ----- picking ----- */
  _bindPointer() {
    const el = this.renderer.domElement;
    const ray = new THREE.Raycaster();
    const ndc = new THREE.Vector2();
    let down = null;
    el.addEventListener('pointerdown', (e) => {
      down = { x: e.clientX, y: e.clientY, t: performance.now() };
    });
    el.addEventListener('pointerup', (e) => {
      if (!down || !this.onSquareClick) return;
      const moved = Math.hypot(e.clientX - down.x, e.clientY - down.y);
      const quick = performance.now() - down.t < 500;
      down = null;
      if (moved > 6 || !quick) return;
      const r = el.getBoundingClientRect();
      ndc.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      ray.setFromCamera(ndc, this.camera);
      const hits = ray.intersectObjects([...this.tiles, this.pieceRoot], true);
      if (!hits.length) return;
      let o = hits[0].object;
      while (o && !(o.userData && o.userData.sq)) o = o.parent;
      if (o) this.onSquareClick(o.userData.sq);
    });
  }
}

/* ======================= UI wiring ======================= */
function boot() {
  const host = document.getElementById('arena3d-host');
  if (!host) return;
  const arena = new Arena3D();
  window.Arena3D = arena;

  const wrapper = host.parentElement;
  const btn3d = document.getElementById('btn-view-3d');
  const btn2d = document.getElementById('btn-view-2d');
  const btnGear = document.getElementById('btn-arena-settings');
  const panel = document.getElementById('arena-settings');
  const qSel = document.getElementById('arena-quality');
  const coordsChk = document.getElementById('arena-coords');
  const resetBtn = document.getElementById('arena-reset-cam');

  function closePanel() {
    if (panel) panel.classList.add('hidden');
  }

  function setMode() {
    const is3d = arena.settings.quality !== '2d';
    wrapper.classList.toggle('mode-3d', is3d);
    btn3d.classList.toggle('active', is3d);
    btn2d.classList.toggle('active', !is3d);
    btn3d.setAttribute('aria-pressed', String(is3d));
    btn2d.setAttribute('aria-pressed', String(!is3d));
    if (qSel) qSel.value = arena.settings.quality;
    if (coordsChk) coordsChk.checked = arena.settings.coords;
    if (btnGear) btnGear.classList.toggle('hidden', !is3d);

    if (is3d) {
      try {
        arena.setActive(true);
      } catch (err) {
        console.warn('3D arena unavailable, using 2D board:', err);
        arena.settings.quality = '2d';
        btn3d.disabled = true;
        btn3d.title = '3D is not supported on this device';
        wrapper.classList.remove('mode-3d');
        btn3d.classList.remove('active');
        btn2d.classList.add('active');
        btn3d.setAttribute('aria-pressed', 'false');
        btn2d.setAttribute('aria-pressed', 'true');
        if (qSel) qSel.value = '2d';
        if (btnGear) btnGear.classList.add('hidden');
        closePanel();
        arena.setActive(false);
      }
    } else {
      closePanel();
      arena.setActive(false);
    }
  }

  btn3d.onclick = () => {
    if (arena.settings.quality === '2d') arena.settings.quality = arena.settings.last3d || 'high';
    arena._saveSettings();
    setMode();
    arena.applyQuality();
  };

  btn2d.onclick = () => {
    if (arena.settings.quality !== '2d') arena.settings.last3d = arena.settings.quality;
    arena.settings.quality = '2d';
    arena._saveSettings();
    setMode();
  };

  if (btnGear && panel) {
    btnGear.onclick = (e) => {
      e.stopPropagation();
      panel.classList.toggle('hidden');
    };
    document.addEventListener('click', (e) => {
      if (!panel.classList.contains('hidden') && !panel.contains(e.target) && e.target !== btnGear) {
        closePanel();
      }
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closePanel();
    });
  }

  if (qSel) {
    qSel.onchange = () => {
      if (qSel.value !== '2d') arena.settings.last3d = qSel.value;
      arena.settings.quality = qSel.value;
      arena._saveSettings();
      setMode();
      if (arena.inited && arena.active) arena.applyQuality();
    };
  }
  if (coordsChk) coordsChk.onchange = () => arena.setCoords(coordsChk.checked);
  if (resetBtn) resetBtn.onclick = () => arena.resetCamera();

  arena.onSquareClick = (sq) => window.dispatchEvent(new CustomEvent('arena3d-square', { detail: sq }));

  setMode();
  window.dispatchEvent(new Event('arena3d-ready'));
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
else boot();
