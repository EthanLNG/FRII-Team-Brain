/* The living network: fine threads that spread like mycelium from the top right corner of the page,
   with neurons where the threads branch. Signals flow along the threads, and a neuron that a
   signal reaches may fire and send new ones on. It is bright on the dashboard, where the largest
   neurons ("hubs") are one per teammate, and faint on the main list pages. The shape is seeded, so
   it is the same on every page and every visit, and it appears with the page already grown: there
   is no separate load-in animation. Pointing near a neuron makes it fire. Decorative only: it pauses
   when the page is hidden or scrolled away, and stands still for people who ask their system for
   reduced motion. */
(() => {
  "use strict";
  const canvas = document.querySelector("canvas.synapse");
  if (!canvas || !canvas.getContext) return;
  const ctx = canvas.getContext("2d");
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
  const ambient = canvas.classList.contains("ambient");
  const team = parseInt(canvas.dataset.hubs || "", 10) || (ambient ? 3 : 4);

  const SKY = "124, 196, 255";
  const SPARK = "222, 242, 255";
  const sky = (a) => `rgba(${SKY}, ${a})`;
  const spark = (a) => `rgba(${SPARK}, ${a})`;
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  // The shape comes from a seeded random; the activity uses the ordinary one.
  let seed = 7;
  const rand = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;
  const chance = Math.random;
  const pick = (list) => list[Math.floor(chance() * list.length)];
  // Breathing follows the wall clock, so it carries on smoothly from one page to the next.
  const now = () => (performance.timeOrigin + performance.now()) / 1000 - 1.7e9;

  let W = 0, H = 0, dpr = 1, R = 1, RX = 1, RY = 1, ox = 0, oy = 0;
  // The dashboard's network is kept at half its natural activity: fewer firings, chain reactions and splits.
  const pace = ambient ? 1 : 0.5;
  let nodes = [], roots = [], fusions = [], cells = [], pulses = [], sparks = [];
  let layer = null;
  let running = false, onScreen = true, last = 0, nextThought = 0;
  const pointer = { x: -1e4, y: -1e4 };

  // ---- Growing the threads ------------------------------------------------------------------

  function node(x, y, parent) {
    const n = { x, y, parent, kids: [], e: Math.hypot((ox - x) / RX, (y - oy) / RY), cell: null, tip: false };
    if (parent) parent.kids.push(n);
    nodes.push(n);
    return n;
  }
  const turn = (from, to) => Math.atan2(Math.sin(to - from), Math.cos(to - from));

  function grow() {
    seed = 7;
    nodes = []; roots = []; fusions = []; cells = []; pulses = []; sparks = [];
    ox = W - 1; oy = 1;
    R = Math.min(W, H * 1.2) * 0.97;
    // How far the threads reach: on the dashboard they spread further left as well as down.
    RY = R;
    RX = ambient ? R : Math.min(W * 0.95, R * 1.55);
    const reachAlong = (a) => 1 / Math.hypot(Math.cos(a) / RX, Math.sin(a) / RY);
    const tips = [];
    const count = ambient ? 4 : 5;
    for (let i = 0; i < count; i++) {
      const root = node(ox - rand() * 12, oy + rand() * 12, null);
      roots.push(root);
      // Fan out between straight down and straight left, mostly down-left.
      const a = Math.PI * (0.53 + ((i + 0.2 + rand() * 0.6) / count) * (ambient ? 0.42 : 0.45));
      tips.push({ n: root, a, life: reachAlong(a) * (0.72 + rand() * 0.28) });
    }
    const limit = 1500; // a safety net; the threads normally stop well before this
    while (tips.length && nodes.length < limit) {
      const t = tips.shift();
      const len = 9 + rand() * 4;
      // A wandering walk that keeps leaning away from the corner.
      t.a += (rand() - 0.5) * 0.55;
      if (t.n.parent) t.a += turn(t.a, Math.atan2(t.n.y - oy, t.n.x - ox)) * 0.05;
      const x = t.n.x + Math.cos(t.a) * len, y = t.n.y + Math.sin(t.a) * len;
      if (x < 6 || y > H - 6 || x > W || y < 0) { t.n.tip = true; continue; }
      const n = node(x, y, t.n);
      t.n = n;
      t.life -= len;
      if (t.life <= 0 || n.e > 0.98) { n.tip = true; continue; }
      tips.push(t);
      // Branch more near the corner, less towards the edge.
      if (rand() < 0.1 * Math.pow(1 - n.e, 1.4)) {
        const side = rand() < 0.5 ? -1 : 1;
        tips.push({ n, a: t.a + side * (0.42 + rand() * 0.6), life: t.life * (0.45 + rand() * 0.4) });
      }
    }
    for (const t of tips) t.n.tip = true;

    // Here and there two threads touch and fuse, which turns the branches into a web.
    const family = (a, b) => {
      for (let p = a, k = 0; p && k < 10; p = p.parent, k++) {
        for (let q = b, j = 0; q && j < 10; q = q.parent, j++) if (p === q) return true;
      }
      return false;
    };
    const fusionLimit = Math.round(nodes.length * 0.05);
    for (let i = 0; i < nodes.length && fusions.length < fusionLimit; i += 2) {
      const a = nodes[i];
      if (a.e < 0.12) continue;
      for (let j = i + 7; j < nodes.length; j += 2) {
        const b = nodes[j];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        if (d > 5 && d < 20 && !family(a, b)) { fusions.push([a, b]); break; }
      }
    }

    // Neurons sit where threads branch: the hubs near the corner, smaller ones further out.
    const junctions = nodes.filter((n) => n.parent && n.kids.length > 1);
    const hubs = clamp(team, 3, 8);
    const want = hubs + (ambient ? 4 : 7);
    const place = (n, hub) => {
      const c = { n, hub, r: hub ? 3.6 + rand() * 1.2 : 2 + rand() * 0.8, phase: rand() * Math.PI * 2, flash: 0, rest: 0, cool: 0, tree: [] };
      const arms = hub ? 5 + Math.floor(rand() * 2) : 3 + Math.floor(rand() * 2);
      const start = rand() * Math.PI * 2;
      for (let k = 0; k < arms; k++) {
        branch(c.tree, n.x, n.y, start + (k / arms) * Math.PI * 2 + (rand() - 0.5) * 0.7, hub ? 11 + rand() * 9 : 7 + rand() * 6, hub ? 1.5 : 1, hub ? 0 : 1);
      }
      n.cell = c;
      cells.push(c);
    };
    const roomy = (n, gap) => !cells.some((c) => Math.hypot(c.n.x - n.x, c.n.y - n.y) < gap);
    const avoid = keepOut();
    const clear = (n) => !avoid.some((k) => n.x > k.l && n.x < k.r && n.y > k.t && n.y < k.b);
    for (const n of junctions.slice().sort((a, b) => a.e - b.e)) {
      if (cells.length >= hubs) break;
      if (n.e > 0.1 && roomy(n, 44) && clear(n)) place(n, true);
    }
    // On the list pages they stay nearer the corner, clear of the page title and its text.
    const reach = ambient ? 0.62 : 0.86;
    const rest = junctions.filter((n) => n.e > 0.25 && n.e < reach);
    for (let tries = 0; cells.length < want && tries < 400 && rest.length; tries++) {
      const n = rest[Math.floor(rand() * rest.length)];
      if (!n.cell && roomy(n, 62) && clear(n)) place(n, false);
    }
  }

  // Where the greeting's words and buttons are, in canvas coordinates. Neurons stay out of those
  // places, so none of them sits in the text like a stray dot; the faint threads may pass behind.
  function keepOut() {
    const box = canvas.getBoundingClientRect();
    const rects = [];
    const add = (r) => rects.push({ l: r.left - box.left - 16, t: r.top - box.top - 16, r: r.right - box.left + 16, b: r.bottom - box.top + 16 });
    for (const el of document.querySelectorAll(".hero-header > :not(.actions)")) {
      const range = document.createRange();
      range.selectNodeContents(el);
      for (const r of range.getClientRects()) add(r);
    }
    for (const el of document.querySelectorAll(".hero-header .actions > *")) add(el.getBoundingClientRect());
    return rects;
  }

  // A short dendrite with its side branches, as tapering curves.
  function branch(out, x, y, angle, len, width, depth) {
    const bend = (rand() - 0.5) * 0.9;
    const ex = x + Math.cos(angle) * len, ey = y + Math.sin(angle) * len;
    const cx = x + Math.cos(angle + bend * 0.5) * len * 0.55, cy = y + Math.sin(angle + bend * 0.5) * len * 0.55;
    out.push({ x, y, cx, cy, ex, ey, w1: width, w2: width * 0.45 });
    if (depth < 2 && rand() < 0.75) {
      const spread = 0.35 + rand() * 0.4;
      branch(out, ex, ey, angle + bend * 0.6 - spread, len * (0.55 + rand() * 0.2), width * 0.45, depth + 1);
      if (rand() < 0.6) branch(out, ex, ey, angle + bend * 0.6 + spread, len * (0.5 + rand() * 0.2), width * 0.45, depth + 1);
    }
  }

  // ---- The still part, drawn once -----------------------------------------------------------

  function paintLayer() {
    layer = document.createElement("canvas");
    layer.width = canvas.width; layer.height = canvas.height;
    const g = layer.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.lineCap = "round";
    const near = (e) => Math.pow(1 - clamp(e, 0, 1), 1.4);

    for (const [a, b] of fusions) {
      g.strokeStyle = sky(0.03 + 0.14 * near((a.e + b.e) / 2));
      g.lineWidth = 0.5;
      g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke();
    }
    // Each thread is drawn through the midpoints of its steps, so it curves instead of zig-zagging.
    for (const n of nodes) {
      const p = n.parent;
      if (!p) continue;
      const k = near(n.e);
      g.strokeStyle = sky(0.045 + 0.3 * k);
      g.lineWidth = 0.4 + 1.25 * k * k;
      const sx = p.parent ? (p.parent.x + p.x) / 2 : p.x, sy = p.parent ? (p.parent.y + p.y) / 2 : p.y;
      g.beginPath();
      g.moveTo(sx, sy);
      g.quadraticCurveTo(p.x, p.y, (p.x + n.x) / 2, (p.y + n.y) / 2);
      if (n.tip) g.lineTo(n.x, n.y);
      g.stroke();
    }
    // The growing tips, a touch brighter.
    for (const n of nodes) {
      if (!n.tip) continue;
      g.fillStyle = sky(0.08 + 0.3 * near(n.e));
      g.beginPath(); g.arc(n.x, n.y, 0.9, 0, Math.PI * 2); g.fill();
    }
    // The neurons' dendrites, tapering from the body outwards.
    for (const c of cells) {
      g.strokeStyle = sky(c.hub ? 0.45 : 0.32);
      for (const s of c.tree) {
        let px = s.x, py = s.y;
        for (let k = 1; k <= 4; k++) {
          const t = k / 4, u = 1 - t;
          const qx = u * u * s.x + 2 * u * t * s.cx + t * t * s.ex, qy = u * u * s.y + 2 * u * t * s.cy + t * t * s.ey;
          g.lineWidth = Math.max(0.35, s.w1 + (s.w2 - s.w1) * (t - 0.125));
          g.beginPath(); g.moveTo(px, py); g.lineTo(qx, qy); g.stroke();
          px = qx; py = qy;
        }
      }
    }
  }

  // ---- Activity -----------------------------------------------------------------------------

  function send(from, to, strength = 1) {
    if (!to || pulses.length >= (ambient ? 7 : 14)) return;
    pulses.push({ a: from, b: to, f: 0, out: from.kids.includes(to), v: (ambient ? 55 : 70) + chance() * 45, trail: [], done: false, s: strength });
  }
  function fire(c, strength = 1) {
    if (c.rest > 0) return;
    c.flash = Math.max(c.flash, strength);
    c.rest = 1.5 + chance();
    send(c.n, pick(c.n.kids), strength);
    if (c.hub || chance() < 0.5) send(c.n, pick(c.n.kids), strength * 0.9);
    if (chance() < 0.5) send(c.n, c.n.parent, strength * 0.9);
  }

  const TRAIL = 16;
  function step(dt) {
    for (const c of cells) {
      c.flash *= Math.exp(-dt * 2.2);
      c.rest = Math.max(0, c.rest - dt);
      c.cool = Math.max(0, c.cool - dt);
      if (c.cool <= 0 && Math.hypot(pointer.x - c.n.x, pointer.y - c.n.y) < 40) { fire(c, 1); c.cool = 1.5; }
    }
    for (let i = pulses.length - 1; i >= 0; i--) {
      const p = pulses[i];
      if (p.done) {
        // The tail catches up with the head and fades.
        p.trail.splice(0, 4);
        if (!p.trail.length) pulses.splice(i, 1);
        continue;
      }
      p.f += (dt * p.v) / Math.max(1, Math.hypot(p.b.x - p.a.x, p.b.y - p.a.y));
      while (p.f >= 1 && !p.done) {
        p.f -= 1;
        const n = p.b;
        if (n.cell) {
          n.cell.flash = Math.max(n.cell.flash, 0.7 * p.s);
          if (chance() < (n.cell.hub ? 0.5 : 0.35) * pace) fire(n.cell, 0.9);
        }
        let next = null;
        if (p.out) {
          if (n.kids.length) {
            next = pick(n.kids);
            if (n.kids.length > 1 && chance() < 0.3 * pace) send(n, n.kids.find((k) => k !== next), p.s * 0.85);
          }
        } else next = n.parent;
        if (next) { p.a = n; p.b = next; }
        else { p.done = true; p.f = 1; sparks.push({ x: n.x, y: n.y, v: p.s }); }
      }
      const f = Math.min(1, p.f);
      p.trail.push(p.a.x + (p.b.x - p.a.x) * f, p.a.y + (p.b.y - p.a.y) * f);
      if (p.trail.length > TRAIL * 2) p.trail.splice(0, 2);
    }
    for (let i = sparks.length - 1; i >= 0; i--) {
      sparks[i].v *= Math.exp(-dt * 3);
      if (sparks[i].v < 0.03) sparks.splice(i, 1);
    }
    // Now and then something starts on its own: a signal out of the corner, or a neuron firing.
    nextThought -= dt;
    if (nextThought <= 0) {
      if (chance() < 0.55 || !cells.length) { const r = pick(roots); send(r, pick(r.kids), 1); }
      else fire(pick(cells), 1);
      nextThought = ambient ? 1.4 + chance() * 2.2 : (0.6 + chance() * 1.2) / pace;
    }
  }

  // ---- Drawing ------------------------------------------------------------------------------

  function draw(t) {
    ctx.clearRect(0, 0, W, H);
    if (layer) ctx.drawImage(layer, 0, 0, W, H);

    // A soft light where the threads come from, breathing slowly.
    const b = 0.5 + 0.5 * Math.sin(t * 0.6);
    const cr = R * 0.5;
    const cg = ctx.createRadialGradient(ox, oy, 0, ox, oy, cr);
    cg.addColorStop(0, sky(0.13 + 0.05 * b)); cg.addColorStop(1, sky(0));
    ctx.fillStyle = cg;
    ctx.fillRect(ox - cr, oy - cr, cr * 2, cr * 2);

    for (const c of cells) {
      const breath = 0.5 + 0.5 * Math.sin(t * 1.05 + c.phase);
      const { x, y } = c.n;
      const halo = c.flash * 0.5 + (c.hub ? 0.06 + breath * 0.06 : 0.02);
      const hr = c.r * (c.hub ? 7 : 6) * (0.75 + c.flash * 0.5);
      const hg = ctx.createRadialGradient(x, y, 0, x, y, hr);
      hg.addColorStop(0, sky(halo)); hg.addColorStop(1, sky(0));
      ctx.fillStyle = hg;
      ctx.beginPath(); ctx.arc(x, y, hr, 0, Math.PI * 2); ctx.fill();
      const r = c.r * (1 + c.flash * 0.22);
      const body = ctx.createRadialGradient(x - r * 0.35, y - r * 0.35, r * 0.1, x, y, r);
      body.addColorStop(0, spark(c.hub ? 0.95 : 0.8));
      body.addColorStop(1, c.flash > 0.3 ? spark(0.85) : sky(c.hub ? 0.85 : 0.6));
      ctx.fillStyle = body;
      ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
    }

    ctx.globalCompositeOperation = "lighter";
    ctx.lineCap = "round";
    for (const p of pulses) {
      const pts = p.trail, n = pts.length / 2;
      for (let k = 1; k < n; k++) {
        const w = k / n;
        ctx.strokeStyle = spark(0.75 * w * p.s);
        ctx.lineWidth = 0.6 + 1.3 * w;
        ctx.beginPath(); ctx.moveTo(pts[2 * k - 2], pts[2 * k - 1]); ctx.lineTo(pts[2 * k], pts[2 * k + 1]); ctx.stroke();
      }
      if (!p.done && n) {
        const hx = pts[pts.length - 2], hy = pts[pts.length - 1];
        const g = ctx.createRadialGradient(hx, hy, 0, hx, hy, 11);
        g.addColorStop(0, spark(0.85 * p.s)); g.addColorStop(0.3, sky(0.3 * p.s)); g.addColorStop(1, sky(0));
        ctx.fillStyle = g;
        ctx.beginPath(); ctx.arc(hx, hy, 11, 0, Math.PI * 2); ctx.fill();
      }
    }
    for (const s of sparks) {
      const g = ctx.createRadialGradient(s.x, s.y, 0, s.x, s.y, 7);
      g.addColorStop(0, spark(0.6 * s.v)); g.addColorStop(1, sky(0));
      ctx.fillStyle = g;
      ctx.beginPath(); ctx.arc(s.x, s.y, 7, 0, Math.PI * 2); ctx.fill();
    }
    ctx.globalCompositeOperation = "source-over";
  }

  // ---- Running ------------------------------------------------------------------------------

  function frame(ts) {
    if (!running) return;
    const dt = Math.min(0.1, (ts - last) / 1000 || 0);
    last = ts;
    step(dt);
    draw(now());
    requestAnimationFrame(frame);
  }
  function start() {
    if (running || reduce.matches || !onScreen || document.hidden) return;
    running = true;
    last = performance.now();
    requestAnimationFrame(frame);
  }
  function stop() { running = false; }

  function resize() {
    const box = canvas.getBoundingClientRect();
    if (!box.width || !box.height) return;
    if (Math.round(box.width) === Math.round(W) && Math.round(box.height) === Math.round(H)) return;
    dpr = Math.min(2, window.devicePixelRatio || 1);
    W = box.width; H = box.height;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    grow();
    paintLayer();
    if (!reduce.matches) {
      // Start mid-thought, so the page opens with the network already alive.
      nextThought = 0;
      for (let i = 0; i < 50; i++) step(1 / 30);
    }
    draw(now());
  }

  window.addEventListener("pointermove", (ev) => {
    const box = canvas.getBoundingClientRect();
    pointer.x = ev.clientX - box.left;
    pointer.y = ev.clientY - box.top;
  }, { passive: true });
  document.documentElement.addEventListener("pointerleave", () => { pointer.x = pointer.y = -1e4; });
  document.addEventListener("visibilitychange", () => (document.hidden ? stop() : start()));
  reduce.addEventListener?.("change", () => { stop(); W = 0; resize(); start(); });
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(([entry]) => {
      onScreen = entry.isIntersecting;
      onScreen ? start() : stop();
    }).observe(canvas);
  }
  if ("ResizeObserver" in window) new ResizeObserver(resize).observe(canvas);
  else window.addEventListener("resize", resize);

  resize();
  start();
})();
