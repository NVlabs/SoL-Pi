// SoL-Pi v2 page: tab panels (a mouse switches by hovering), sortable tables, the clickable swarm map and the call scrubber of the Model Switch map.
// Everything here enhances markup that build.py writes and that reads correctly without this script.
(() => {
  const SVGNS = 'http://www.w3.org/2000/svg';
  const el = (tag, attrs = {}, ns) => {
    const n = ns ? document.createElementNS(ns, tag) : document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    return n;
  };

  // ---------------------------------------------------------------- tab panels
  function initTabs(root) {
    const tabs = [...root.querySelectorAll(':scope > .v2-tabs-bar [role="tab"]')];
    const panels = tabs.map((t) => document.getElementById(t.getAttribute('aria-controls')));
    const bar = root.querySelector(':scope > .v2-tabs-bar');
    // One pill behind the tabs slides to the selected tab, instead of each tab filling its own background.
    const pill = el('span', { class: 'v2-tabs-pill', 'aria-hidden': 'true' });
    bar.prepend(pill);
    bar.classList.add('has-pill');
    let current = 0;
    const place = () => {
      const t = tabs[current];
      pill.style.width = `${t.offsetWidth}px`;
      pill.style.height = `${t.offsetHeight}px`;
      pill.style.transform = `translate(${t.offsetLeft}px, ${t.offsetTop}px)`;
    };
    const select = (k, focus) => {
      current = k;
      place();
      tabs.forEach((t, i) => {
        const on = i === k;
        t.setAttribute('aria-selected', on ? 'true' : 'false');
        t.tabIndex = on ? 0 : -1;
        panels[i].classList.toggle('is-active', on);
        panels[i].setAttribute('aria-hidden', on ? 'false' : 'true');
        panels[i].inert = !on;
      });
      if (focus) tabs[k].focus();
      const t = tabs[k];   // keep the selected tab in view inside a scrolling bar, without scrolling the page
      const left = t.offsetLeft - bar.clientWidth / 2 + t.offsetWidth / 2;
      if (bar.scrollWidth > bar.clientWidth) bar.scrollTo({ left, behavior: 'smooth' });
      root.dispatchEvent(new CustomEvent('v2-tab', { detail: { index: k, key: tabs[k].dataset.key || '' } }));
    };
    let hover = 0;   // a mouse switches tabs by resting on them; a short delay ignores a pointer sweeping across the bar
    tabs.forEach((t, i) => {
      t.addEventListener('pointerenter', (e) => {
        if (e.pointerType !== 'mouse') return;
        clearTimeout(hover);
        hover = setTimeout(() => { if (t.getAttribute('aria-selected') !== 'true') select(i); }, 80);
      });
      t.addEventListener('pointerleave', () => clearTimeout(hover));
      t.addEventListener('click', () => select(i));   // touch and keyboard still select by tapping or pressing
      t.addEventListener('keydown', (e) => {
        const k = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
        if (k === undefined) return;
        e.preventDefault();
        select((k + tabs.length) % tabs.length, true);
      });
    });
    root.v2Select = select;
    root.v2Place = place;
    // First layout without transitions, so hidden panels do not fade out and the pill does not slide in on load.
    root.classList.add('is-ready', 'is-settling');
    select(Math.max(0, tabs.findIndex((t) => t.getAttribute('aria-selected') === 'true')));
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('is-settling')));
    if ('ResizeObserver' in window) {   // web fonts and narrow screens change the tab widths after the first layout
      const ro = new ResizeObserver(place);
      tabs.forEach((t) => ro.observe(t));
    }
  }

  // ---------------------------------------------------------------- top-level benchmark suite switcher (click only)
  function initSuite(root) {
    const tabs = [...root.querySelectorAll(':scope > .v2-suite-bar [role="tab"]')];
    const panels = tabs.map((t) => document.getElementById(t.getAttribute('aria-controls')));
    const bar = root.querySelector(':scope > .v2-suite-bar');
    const ind = el('span', { class: 'v2-suite-indicator', 'aria-hidden': 'true' });
    bar.prepend(ind);
    let current = 0;
    const place = () => {
      const t = tabs[current];
      ind.style.width = `${t.offsetWidth}px`;
      ind.style.transform = `translateX(${t.offsetLeft}px)`;
    };
    const select = (k, focus) => {
      current = k;
      place();
      tabs.forEach((t, i) => {
        const on = i === k;
        t.setAttribute('aria-selected', on ? 'true' : 'false');
        t.tabIndex = on ? 0 : -1;
        panels[i].classList.toggle('is-active', on);
        panels[i].setAttribute('aria-hidden', on ? 'false' : 'true');
        panels[i].inert = !on;
      });
      panels[k].querySelectorAll('[data-v2-tabs]').forEach((inner) => inner.v2Place && inner.v2Place());
      if (focus) tabs[k].focus();
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => select(i));
      t.addEventListener('keydown', (e) => {
        const k = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
        if (k === undefined) return;
        e.preventDefault();
        select((k + tabs.length) % tabs.length, true);
      });
    });
    root.v2Select = select;
    root.classList.add('is-ready', 'is-settling');
    select(Math.max(0, tabs.findIndex((t) => t.getAttribute('aria-selected') === 'true')));
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('is-settling')));
    if ('ResizeObserver' in window) {
      const ro = new ResizeObserver(place);
      tabs.forEach((t) => ro.observe(t));
    }
  }

  // ---------------------------------------------------------------- sortable tables
  function cellValue(td) {
    const text = td.textContent.trim();
    const paren = text.match(/\(([−\-+]?[\d.,]+)\)/);
    const m = (paren ? paren[1] : text).replace(/−/g, '-').replace(/,/g, '').match(/[-+]?\d*\.?\d+/);
    return m ? { num: parseFloat(m[0]) } : { str: text.toLowerCase() };
  }
  function initTable(table) {
    const body = table.tBodies[0];
    if (!body) return;
    const rows = [...body.rows];
    const pinned = (r) => r.cells[0] && r.cells[0].querySelector('strong') && r.cells[0].textContent.trim() === r.cells[0].querySelector('strong').textContent.trim();
    const free = rows.filter((r) => !pinned(r));
    if (free.length < 3 || free.some((r) => !r.cells[0] || !r.cells[0].textContent.trim())) return;   // grouped tables stay as written
    const heads = [...table.tHead.rows[0].cells];
    const original = rows.slice();
    let state = { col: -1, dir: 0 };
    heads.forEach((th, c) => {
      const b = el('button', { type: 'button', class: 'v2-sort' });
      b.innerHTML = th.innerHTML + '<span class="v2-sort-mark" aria-hidden="true"></span>';
      th.textContent = '';
      th.appendChild(b);
      b.addEventListener('click', () => {
        const dir = state.col === c ? (state.dir === -1 ? 1 : state.dir === 1 ? 0 : -1) : -1;
        state = { col: c, dir };
        heads.forEach((h, i) => h.setAttribute('aria-sort', i === c && dir ? (dir > 0 ? 'ascending' : 'descending') : 'none'));
        let order = original.filter((r) => !pinned(r));
        if (dir) {
          order = order.slice().sort((a, z) => {
            const va = cellValue(a.cells[c]), vz = cellValue(z.cells[c]);
            if (va.num !== undefined && vz.num !== undefined) return dir * (va.num - vz.num);
            return dir * String(va.str ?? va.num).localeCompare(String(vz.str ?? vz.num));
          });
        }
        [...order, ...original.filter(pinned)].forEach((r) => body.appendChild(r));
      });
      th.setAttribute('aria-sort', 'none');
    });
    table.classList.add('is-sortable');
  }

  // ---------------------------------------------------------------- figures that animate by themselves
  // Each figure stays a static SVG <img>; an SVG layer with the same viewBox lies on top and is redrawn from one clock,
  // in the spirit of the v1 page's relay pulses: small tokens travel the lines, stations pulse as they are reached.
  // A figure plays while a third of it is on screen and pauses when it leaves. With reduced motion nothing is added.
  const REDUCE = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
  const smooth = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
  const outCubic = (x) => 1 - Math.pow(1 - clamp(x), 3);
  const add = (parent, tag, attrs) => { const n = el(tag, attrs, SVGNS); parent.appendChild(n); return n; };
  const set = (n, attrs) => { for (const k in attrs) n.setAttribute(k, attrs[k]); };
  const bump = (t, e, w) => Math.exp(-(((t - e) / w) ** 2));        // a soft peak at time e

  function animLayer(fig, vw, vh) {
    const wrap = fig.querySelector('.v2-anim-wrap');
    const svg = el('svg', { viewBox: `0 0 ${vw} ${vh}`, class: 'v2-anim-layer', 'aria-hidden': 'true', preserveAspectRatio: 'none' }, SVGNS);
    wrap.appendChild(svg);
    return svg;
  }
  // a ring that grows from r0 by dr and fades out, starting at time e, lasting d seconds
  function pulser(parent, cx, cy, r0, colour, width = 2.6, dr = 12, d = 0.8) {
    const c = add(parent, 'circle', { cx, cy, r: r0, fill: 'none', stroke: colour, 'stroke-width': width, opacity: 0 });
    return (t, ...events) => {
      let best = -1;
      for (const e of events) { const x = (t - e) / d; if (x >= 0 && x <= 1) best = x; }
      if (best < 0) { c.setAttribute('opacity', 0); return; }
      set(c, { r: (r0 + dr * outCubic(best)).toFixed(2), opacity: (0.85 * (1 - best)).toFixed(3) });
    };
  }
  function tokenOf(parent, attrs) {
    const c = add(parent, 'circle', { ...attrs, opacity: 0 });
    return { at: (x, y, o = 1) => set(c, { cx: x.toFixed(2), cy: y.toFixed(2), opacity: o }), hide: () => c.setAttribute('opacity', 0), node: c };
  }
  function runClock(fig, period, draw) {
    let t = 0, last = null, playing = false, raf = 0;
    const frame = (now) => {
      if (!playing) return;
      if (last !== null) t = (t + Math.min(0.1, (now - last) / 1000)) % period;
      last = now; draw(t); raf = requestAnimationFrame(frame);
    };
    const play = () => { if (!playing) { playing = true; last = null; raf = requestAnimationFrame(frame); } };
    const pause = () => { playing = false; cancelAnimationFrame(raf); };
    draw(0);
    // the observer is kept on the figure, so it lives as long as the figure does
    fig.v2Observer = new IntersectionObserver((es) => es.forEach((e) => (e.intersectionRatio >= 0.3 ? play() : pause())),
      { threshold: [0, 0.3, 0.6, 1] });
    fig.v2Observer.observe(fig);
    fig.v2Seek = (s) => { pause(); t = s % period; draw(t); };        // used by tests to draw one moment
    fig.v2State = () => ({ t, playing });                              // likewise, for tests
  }
  // nearest arc length along a path to a point (sampled once)
  function lengthAt(path, x, y) {
    const L = path.getTotalLength();
    let best = 0, bd = Infinity;
    for (let s = 0; s <= L; s += 2) { const p = path.getPointAtLength(s); const d = (p.x - x) ** 2 + (p.y - y) ** 2; if (d < bd) { bd = d; best = s; } }
    return best;
  }

  // Agent Swarm map (1200 x 620): briefs go out along every group line and its stations light up; inside a worker the
  // session leaves the frontier track for the cheaper one; compact reports come back and the evidence ring lights where
  // they cross it; the ring pushes findings round; review + merge carries the accepted result to the Solution.
  const SWARM = {
    groups: [
      { hue: '#4376b6', d: 'M440 310L231.62 101.62A26 26 0 0 0 213.23 94L50 94', x: [328, 198],
        st: [[239.45, 109.45], [194, 94], [146, 94], [98, 94], [50, 94]] },
      { hue: '#6a488e', d: 'M440 310L50 310', x: [300, 310], st: [[146, 310], [98, 310], [50, 310]] },
      { hue: '#a85578', d: 'M440 310L231.62 518.38A26 26 0 0 1 213.23 526L50 526', x: [328, 422],
        st: [[194, 526], [146, 526], [98, 526], [50, 526]] },
      { hue: '#8f3f26', d: 'M440 310L648.38 518.38A26 26 0 0 0 666.77 526L830 526', x: [552, 422],
        st: [[640.55, 510.55], [686, 526], [734, 526], [782, 526], [830, 526]] },
      { hue: '#9b690b', d: 'M440 310L648.38 101.62A26 26 0 0 1 666.77 94L782 94', x: [552, 198],
        st: [[686, 94], [734, 94], [782, 94]] },
    ],
    ring: 'M572.38 401.62L531.62 442.38A26 26 0 0 1 513.23 450L366.77 450A26 26 0 0 1 348.38 442.38L307.62 401.62A26 26 0 0 1 300 383.23L300 236.77A26 26 0 0 1 307.62 218.38L348.38 177.62A26 26 0 0 1 366.77 170L513.23 170A26 26 0 0 1 531.62 177.62L572.38 218.38A26 26 0 0 1 580 236.77L580 383.23A26 26 0 0 1 572.38 401.62Z',
  };
  function animateSwarm(fig) {
    const svg = animLayer(fig, 1200, 620);
    const P = 11, V = 300, R0 = 50;                             // loop length (s), token speed (units/s), coordinator rim
    const defs = add(svg, 'defs', {});
    const mask = add(defs, 'mask', { id: 'v2-ring-cut' });
    add(mask, 'rect', { x: 0, y: 0, width: 1200, height: 620, fill: 'white' });
    add(mask, 'rect', { x: 572, y: 297, width: 16, height: 26, fill: 'black' });   // where the main line crosses the ring
    for (const g of SWARM.groups) add(mask, 'circle', { cx: g.x[0], cy: g.x[1], r: 11.5, fill: 'black' });   // keep the roundels white
    const glow = add(svg, 'path', { d: SWARM.ring, fill: 'none', stroke: '#3fae9f', 'stroke-width': 10, opacity: 0, mask: 'url(#v2-ring-cut)' });
    const ringPath = add(svg, 'path', { d: SWARM.ring, fill: 'none', stroke: 'none' });
    const fx = add(svg, 'g', {});
    const tokens = add(svg, 'g', {});
    const G = SWARM.groups.map((g, k) => {
      const path = add(svg, 'path', { d: g.d, fill: 'none', stroke: 'none' });
      const L = path.getTotalLength();
      const sl = g.st.map(([x, y]) => lengthAt(path, x, y));
      const xl = lengthAt(path, g.x[0], g.x[1]);
      return { ...g, path, L, sl, xl, k,
        out: 0.35 + 0.14 * k, back: 4.6 + 0.16 * k,
        stPulse: g.st.map(([x, y]) => pulser(fx, x, y, 18, g.hue, 2.6, 10, 0.7)),
        xPulse: pulser(fx, g.x[0], g.x[1], 9, '#055959', 2.6, 12, 0.8),
        brief: tokenOf(tokens, { r: 8.5, fill: g.hue, stroke: '#fff', 'stroke-width': 3 }),
        report: tokenOf(tokens, { r: 8, fill: '#fff', stroke: g.hue, 'stroke-width': 3.6 }) };
    });
    const ringL = ringPath.getTotalLength();
    const ringX = G.map((g) => lengthAt(ringPath, g.x[0], g.x[1]));
    const ringXPulse = G.map((g) => pulser(fx, g.x[0], g.x[1], 9, '#055959', 2, 9, 0.6));
    const coord = pulser(fx, 440, 310, 44, '#101114', 2.6, 16, 0.9);
    const sol = pulser(fx, 790, 310, 18, '#101114', 2.6, 14, 0.9);
    const sw = [pulser(fx, 1056, 184, 16, '#76b900', 2.6, 12, 0.8), pulser(fx, 1056, 244, 16, '#76b900', 2.6, 12, 0.8)];
    const push = tokenOf(tokens, { r: 8, fill: '#055959', stroke: '#fff', 'stroke-width': 3 });
    const merge = tokenOf(tokens, { r: 8.5, fill: '#5c6058', stroke: '#fff', 'stroke-width': 3 });
    const inset = tokenOf(tokens, { r: 9, fill: '#fff', stroke: '#101114', 'stroke-width': 4 });
    const P0 = 7.0, PD = 1.8, M0 = 8.8, MD = 0.95, I0 = 2.5;
    const lastBack = Math.max(...G.map((g) => g.back + (g.L - R0) / V));
    runClock(fig, P, (t) => {
      let lit = 0;
      for (const g of G) {
        const a = R0 + (t - g.out) * V;                         // brief, coordinator's rim -> end of the line
        if (a >= R0 && a <= g.L) { const p = g.path.getPointAtLength(a); g.brief.at(p.x, p.y); } else g.brief.hide();
        g.stPulse.forEach((f, i) => f(t, g.out + (g.sl[i] - R0) / V));
        const b = g.L - (t - g.back) * V;                       // compact report, end of the line -> coordinator's rim
        if (b >= R0 && b <= g.L) { const p = g.path.getPointAtLength(b); g.report.at(p.x, p.y); } else g.report.hide();
        const cross = g.back + (g.L - g.xl) / V;
        g.xPulse(t, cross);
        lit += 0.75 * bump(t, cross + 0.1, 0.4);
      }
      const q = (t - P0) / PD;                                   // the ring pushes findings round
      if (q >= 0 && q <= 1) { const s = (ringX[1] + smooth(q) * ringL) % ringL; const p = ringPath.getPointAtLength(s); push.at(p.x, p.y, Math.min(1, 6 * Math.min(q, 1 - q))); lit += 0.45 * Math.min(1, 5 * Math.min(q, 1 - q)); } else push.hide();
      ringXPulse.forEach((f, k) => { const d = ((ringX[k] - ringX[1] + ringL) % ringL) / ringL; f(t, P0 + PD * d); });
      glow.setAttribute('opacity', Math.min(0.85, lit).toFixed(3));
      coord(t, 0, lastBack);
      const m = (t - M0) / MD;                                   // review + merge to the Solution
      if (m >= 0 && m <= 1) merge.at(492 + smooth(m) * 278, 310); else merge.hide();
      sol(t, M0 + MD);
      const u = t - I0;                                           // inside each worker: frontier -> switch -> cheaper
      if (u >= 0 && u < 3.0) {
        let x, y, cheap = false;
        if (u < 0.9) { x = 1004 + smooth(u / 0.9) * 52; y = 184; }
        else if (u < 1.3) { x = 1056; y = 184 + smooth((u - 0.9) / 0.4) * 60; cheap = u > 1.1; }
        else { x = 1056 + smooth((u - 1.3) / 1.2) * 104; y = 244; cheap = true; }
        const o = u > 2.6 ? 1 - (u - 2.6) / 0.4 : Math.min(1, u * 5);
        inset.at(x, y, o);
        inset.node.setAttribute('stroke', cheap ? '#5a8f00' : '#101114');
      } else inset.hide();
      sw.forEach((f) => f(t, I0 + 0.9));
    });
  }

  // Model Switch strip map (950 x 687): the session travels the calls by itself; checks and switches light up as it
  // passes them, with the part numbers they belong to; the ticket below fills with what the frontier model will read.
  function animateSwitch(fig) {
    const svg = animLayer(fig, 950, 687);
    const P = 13.6, PER = 0.16;                                   // loop length, seconds per call
    const X = (k) => 56 + 12 * k, YF = 150, YC = 230;
    const wash = add(svg, 'g', {});
    const own = add(wash, 'rect', { x: 84, y: 422, height: 70, width: 0, fill: '#101114', opacity: 0.07 });
    const voidW = add(wash, 'rect', { x: 303, y: 422, height: 70, width: 0, fill: '#8f928a', opacity: 0 });
    const fresh = add(wash, 'rect', { x: 662, y: 422, height: 70, width: 0, fill: '#101114', opacity: 0.07 });
    const stub = add(svg, 'rect', { x: 593, y: 417, width: 66, height: 80, rx: 8, fill: 'none', stroke: '#76b900', 'stroke-width': 3, opacity: 0 });
    const fx = add(svg, 'g', {});
    const tk = add(svg, 'g', {});
    // times of the session's moves
    const T = { d1: 20 * PER, c1: 20 * PER + 0.45 };
    T.u1 = T.c1 + 30 * PER; T.f2 = T.u1 + 0.45; T.d2 = T.f2 + 10 * PER; T.c3 = T.d2 + 0.45; T.end = T.c3 + 0.8;
    const at = (t) => {                                           // position and lane of the session at time t
      if (t < T.d1) return [X(t / PER), YF, 'f'];
      if (t < T.c1) return [X(20), YF + smooth((t - T.d1) / 0.45) * 80, t - T.d1 > 0.22 ? 'c' : 'f'];
      if (t < T.u1) return [X(20 + (t - T.c1) / PER), YC, 'c'];
      if (t < T.f2) return [X(50), YC - smooth((t - T.u1) / 0.45) * 80, t - T.u1 > 0.22 ? 'f' : 'c'];
      if (t < T.d2) return [X(50 + (t - T.f2) / PER), YF, 'f'];
      if (t < T.c3) return [X(60), YF + smooth((t - T.d2) / 0.45) * 80, t - T.d2 > 0.22 ? 'c' : 'f'];
      if (t < T.end) return [X(60) + smooth((t - T.c3) / 0.8) * 96, YC, 'c'];
      return null;
    };
    const halo = tokenOf(tk, { r: 16, fill: 'rgba(16,17,20,0.12)', stroke: 'none' });
    const dot = tokenOf(tk, { r: 9, fill: '#fff', stroke: '#101114', 'stroke-width': 4 });
    const G = '#76b900', INK = '#101114';
    const pulses = [
      [pulser(fx, X(10), YF, 8.2, INK, 2.2, 10, 0.7), [10 * PER]],                      // hand-off judge: no switch yet
      [pulser(fx, X(30), YC, 8.2, INK, 2.2, 10, 0.7), [T.c1 + 10 * PER]],               // return judge: keep working
      [pulser(fx, X(40), YC, 8.2, INK, 2.2, 10, 0.7), [T.c1 + 20 * PER]],
      [pulser(fx, X(20), YF, 16, G), [T.d1]], [pulser(fx, X(20), YC, 16, G), [T.d1]],
      [pulser(fx, X(50), YF, 16, G), [T.u1]], [pulser(fx, X(50), YC, 16, G), [T.u1]],
      [pulser(fx, X(60), YF, 16, G), [T.d2]], [pulser(fx, X(60), YC, 16, G), [T.d2]],
      [pulser(fx, 270, 190, 12.5, G, 2.4, 9, 0.8), [T.d1]],                              // 01 hand-off judge
      [pulser(fx, 750, 190, 12.5, G, 2.4, 9, 0.8), [T.d2]],
      [pulser(fx, 395.87, 204.5, 12.5, G, 2.4, 9, 0.8), [T.c1 + PER]],                   // 04 keep-working line
      [pulser(fx, 630, 190, 12.5, G, 2.4, 9, 0.8), [T.u1]],                              // 02 return judge
      [pulser(fx, 626, 398.68, 12.5, G, 2.4, 9, 0.8), [T.f2]],                           // 03 hand-back note
      [pulser(fx, 68.5, 556, 12.5, G, 2.2, 8, 0.8), [T.d1, T.d2]],                       // the key rows, in step
      [pulser(fx, 68.5, 585, 12.5, G, 2.2, 8, 0.8), [T.u1]],
      [pulser(fx, 68.5, 614, 12.5, G, 2.2, 8, 0.8), [T.f2]],
      [pulser(fx, 68.5, 643, 12.5, G, 2.2, 8, 0.8), [T.c1 + PER]],
    ];
    runClock(fig, P, (t) => {
      const pos = at(t);
      if (pos) {
        let fade = t > T.end - 0.3 ? (T.end - t) / 0.3 : Math.min(1, t * 6);
        if (t < T.d1) fade = Math.min(fade, clamp((pos[0] - 140) / 24));   // the FRONTIER plate covers calls 0-7: appear past it
        dot.at(pos[0], pos[1], fade); halo.at(pos[0], pos[1], fade);
        dot.node.setAttribute('stroke', pos[2] === 'c' ? '#5a8f00' : INK);
        halo.node.setAttribute('fill', pos[2] === 'c' ? 'rgba(118,185,0,0.28)' : 'rgba(16,17,20,0.12)');
      } else { dot.hide(); halo.hide(); }
      for (const [f, ev] of pulses) f(t, ...ev);
      // the ticket: the frontier model's own turns, the cheaper model's transcript (dropped on return), the note, new turns
      const reset = 1 - smooth((t - 12.3) / 0.8);
      own.setAttribute('width', (210 * clamp(t / T.d1)).toFixed(1));
      own.setAttribute('opacity', (0.07 * reset).toFixed(3));
      const grow = clamp((t - T.c1) / (T.u1 - T.c1));
      voidW.setAttribute('width', (288 * grow).toFixed(1));
      voidW.setAttribute('opacity', (t < T.u1 ? 0.16 * grow : 0.16 * (1 - smooth((t - T.u1) / 0.6))).toFixed(3));
      stub.setAttribute('opacity', (0.9 * bump(t, T.f2, 0.35)).toFixed(3));
      fresh.setAttribute('width', (112 * clamp((t - T.f2) / (T.d2 - T.f2))).toFixed(1));
      fresh.setAttribute('opacity', (0.07 * reset).toFixed(3));
    });
  }

  // Observation single-trajectory trace (740 x 344): a playhead glides across one real two-hour run
  // (Equivalence classes, 257 calls, 97% agreement) from 0 to 120 min, revealing the trajectory and
  // hopping between Explore (teal), Decide (charcoal) and Execute (green).
  const TRACE_RUNS = [
    ['E',0.1,0.1],['X',0.6,0.6],['D',0.8,0.8],['X',2.8,2.8],['D',3.1,3.1],['X',3.3,3.6],['D',4.4,4.4],['X',4.7,4.7],
    ['D',7.9,7.9],['X',8.1,15.1],['D',17.3,17.3],['X',17.5,19.0],['D',19.1,19.1],['X',19.5,19.8],['D',19.9,19.9],
    ['X',20.2,27.0],['D',27.2,27.2],['X',27.4,27.4],['D',28.4,28.4],['X',29.1,29.1],['D',29.3,29.3],['X',29.5,32.7],
    ['D',33.3,33.3],['X',33.7,34.1],['D',34.3,34.3],['X',34.4,34.7],['D',34.9,34.9],['X',35.0,35.0],['D',35.4,35.4],
    ['X',35.7,35.7],['D',36.0,36.0],['X',36.8,36.8],['D',37.0,37.0],['X',37.7,37.7],['D',38.1,38.1],['X',38.8,43.8],
    ['D',45.2,45.2],['X',45.9,46.8],['D',48.8,48.8],['X',49.5,53.8],['D',55.5,57.0],['X',57.7,58.7],['D',59.9,59.9],
    ['X',60.5,62.1],['D',64.7,64.7],['X',65.7,65.7],['D',66.5,66.5],['X',67.9,70.2],['D',71.7,71.7],['X',72.9,75.5],
    ['D',76.0,76.0],['X',76.1,76.1],['D',76.4,76.4],['X',76.6,80.4],['D',80.4,81.0],['X',81.3,83.9],['D',84.2,84.2],
    ['X',84.4,85.6],['D',85.9,85.9],['X',86.2,90.0],['D',90.7,90.7],['X',91.0,94.6],['D',95.1,95.8],['X',96.3,101.5],
    ['D',102.3,102.3],['X',102.9,106.9],['D',107.2,107.2],['X',107.5,111.1],['D',111.2,111.2],['X',111.6,115.5],
    ['D',115.9,115.9],['X',116.4,119.3],
  ];
  function animateTrace(fig) {
    const svg = animLayer(fig, 740, 344);
    const zh = (document.documentElement.lang || '').toLowerCase().startsWith('zh');
    const RX0 = 314, RX1 = 718, RW = RX1 - RX0, PLAY = 13.2, P = 15.0;
    const RAIL = { E: 124, D: 182, X: 240 };
    const COL = { E: '#0e8a88', D: '#262a2e', X: '#76b900' };
    const HALO = { E: 'rgba(14,138,136,0.24)', D: 'rgba(38,42,46,0.20)', X: 'rgba(118,185,0,0.28)' };
    const LAB = zh ? { E: '探索', D: '做决定', X: '执行' } : { E: 'Explore', D: 'Decide', X: 'Execute' };
    const toX = (m) => RX0 + RW * clamp(m / 120);
    // Build contiguous time intervals [start_m, end_m, code] covering 0..120
    const segs = TRACE_RUNS.map(([k, a, b], i) => {
      const prev = i === 0 ? 0 : (TRACE_RUNS[i - 1][2] + a) / 2;
      const next = i === TRACE_RUNS.length - 1 ? 120 : (b + TRACE_RUNS[i + 1][1]) / 2;
      return { k, a, b, s: prev, e: next, y: RAIL[k], cx: toX((a + Math.max(b, a + 0.5)) / 2) };
    });
    const veil = add(svg, 'rect', { x: RX0, y: 98, width: RW + 6, height: 174, fill: '#ffffff', opacity: 0.76 });
    const guide = add(svg, 'line', { x1: RX0, y1: 98, x2: RX0, y2: 286, stroke: '#1f2328', 'stroke-width': 1.1, 'stroke-dasharray': '3 3', opacity: 0.35 });
    const railRing = add(svg, 'rect', { x: RX0 - 69, y: RAIL.E - 11.5, width: 60, height: 23, rx: 11.5, fill: 'none', stroke: COL.E, 'stroke-width': 1.8, opacity: 0.55 });
    const fx = add(svg, 'g', {});
    const decPulses = segs.filter((g) => g.k === 'D').map((g) => [pulser(fx, g.cx, RAIL.D, 4.5, COL.D, 1.8, 10, 0.65), (g.a / 120) * PLAY]);
    const expPulse = pulser(fx, toX(0.35), RAIL.E, 5, COL.E, 2, 11, 0.75);
    const halo = tokenOf(svg, { r: 12.5, fill: HALO.E, stroke: 'none' });
    const dot = tokenOf(svg, { r: 5.8, fill: '#ffffff', stroke: COL.E, 'stroke-width': 3.0 });
    // Live status pill at top right
    const pill = add(svg, 'g', {});
    add(pill, 'rect', { x: 564, y: 60, width: 154, height: 22, rx: 11, fill: '#f6f7f5', stroke: '#dedfdc', 'stroke-width': 0.9 });
    const pDot = add(pill, 'circle', { cx: 577, cy: 71, r: 4, fill: COL.E });
    const pTxt = add(pill, 'text', { x: 586, y: 74.6, style: "font-family:'Arial','Helvetica Neue','PingFang SC',sans-serif;font-size:10px;font-weight:700;fill:#1f2328" });

    runClock(fig, P, (t) => {
      const done = t >= PLAY;
      const m = done ? 120 : (t / PLAY) * 120;
      const x = toX(m);
      const vw = Math.max(0, RX1 + 6 - x);
      set(veil, { x: x.toFixed(2), width: vw.toFixed(2), opacity: done ? 0 : 0.76 });
      set(guide, { x1: x.toFixed(2), x2: x.toFixed(2), opacity: done ? 0 : 0.35 });

      let idx = segs.findIndex((g) => m <= g.e);
      if (idx < 0) idx = segs.length - 1;
      const cur = segs[idx];
      let y = cur.y;
      if (!done && idx > 0 && m - cur.s < 0.7) {
        y = segs[idx - 1].y + (cur.y - segs[idx - 1].y) * smooth((m - cur.s) / 0.7);
      }
      if (!done) {
        dot.at(x, y, 1); halo.at(x, y, 1);
        dot.node.setAttribute('stroke', COL[cur.k]);
        halo.node.setAttribute('fill', HALO[cur.k]);
        set(railRing, { y: (RAIL[cur.k] - 11.5).toFixed(1), stroke: COL[cur.k], opacity: 0.55 });
        pDot.setAttribute('fill', COL[cur.k]);
        pTxt.textContent = zh ? `${Math.round(m)} 分钟 · ${LAB[cur.k]}` : `${Math.round(m)} min · ${LAB[cur.k]}`;
      } else {
        dot.hide(); halo.hide();
        railRing.setAttribute('opacity', 0);
        pDot.setAttribute('fill', COL.D);
        pTxt.textContent = zh ? '120 分钟 · 35 次做决定' : '120 min · 35 decisions';
      }
      expPulse(t, 0.02);
      for (const [fn, ev] of decPulses) fn(t, ev);
    });
  }

  // The base image supplies the labels, the waveform and both measured paste times.
  // Reveal the same recording for both rows, then replace each transcript in one paste.
  function animateDictation(fig) {
    const svg = animLayer(fig, 760, 304);
    const zh = document.documentElement.lang.toLowerCase().startsWith('zh');
    const ink = '#101114', muted = '#6b7077', green = '#76b900', stone = '#f5f6f3';
    const start = 350, release = 4350, period = 10.7;
    const unit = zh ? ' 秒' : ' s';
    const lines = zh ? [
      ['嗯，', '今天', '上午', '把', ' CUDA', ' kernel ', '发', '一下，'],
      ['不，', '午饭', '后', '发，', '然后', '同步', '一下', '团队。'],
    ] : [
      ['Um,', 'let’s', 'ship', 'the', 'new', 'CUDA', 'kernel', 'now,'],
      ['no,', 'after', 'lunch,', 'and', 'ping', 'the', 'team.'],
    ];
    const clean = zh ? ['今天午饭后把 CUDA kernel 发一下，', '然后同步一下团队。']
      : ['Let’s ship the new CUDA kernel after lunch,', 'and ping the team.'];
    const wordCount = lines[0].length + lines[1].length;
    svg.style.fontFamily = "'Geist','Arial','PingFang SC','Noto Sans CJK SC',sans-serif";
    svg.style.fontVariantNumeric = 'tabular-nums';
    function label(parent, x, y, size, fill, weight = 400, anchor = 'start') {
      return add(parent, 'text', { x, y, fill, 'font-size': size, 'font-weight': weight, 'text-anchor': anchor });
    }

    // The key travels down to its lower edge when pressed.
    add(svg, 'rect', { x: 16, y: 54, width: 150, height: 48, fill: stone });
    add(svg, 'rect', { x: 24, y: 64, width: 42, height: 32, rx: 7, fill: '#d6d9d2', stroke: '#c4c8c1' });
    const key = add(svg, 'g', {});
    const cap = add(key, 'rect', { x: 24, y: 61, width: 42, height: 32, rx: 7 });
    const fn = label(key, 45, 82, 15, ink, 600, 'middle');
    fn.textContent = 'Fn';
    const phase = label(svg, 79, 83, 14, '#404549');
    const veil = add(svg, 'rect', { y: 55, height: 46, fill: stone, opacity: 0.82 });
    const head = add(svg, 'rect', { y: 57, width: 2.5, height: 42, rx: 1.25, fill: green });
    add(svg, 'rect', { x: 617, y: 54, width: 132, height: 48, fill: stone });
    const clock = label(svg, 736, 84, 18, ink, 500, 'end');

    function row(y, lag, duration, accent, refresh = 1) {
      add(svg, 'rect', { x: 150, y: y - 36, width: 461, height: 72, fill: 'white' });
      const words = add(svg, 'g', {});
      const first = label(words, 168, y - 5, 17, '#474c51');
      const last = label(words, 168, y + 19, 17, '#474c51');
      const cursor = add(first, 'tspan', { dx: 2, fill: accent });
      cursor.textContent = '|';
      // Reuse the static time above the changing status.
      add(svg, 'rect', { x: 611, y: y - 33, width: 29, height: 48, fill: 'white' });
      add(svg, 'rect', { x: 611, y: y + 3, width: 134, height: 28, fill: 'white' });
      const status = label(svg, 736, y + 19, 14, muted, 400, 'end');
      const ring = add(svg, 'g', { transform: `translate(628 ${y - 12}) rotate(-90)`, fill: 'none', 'stroke-width': 2 });
      add(ring, 'circle', { r: 9, stroke: '#e2e4df' });
      const arc = add(ring, 'circle', { r: 9, stroke: accent, 'stroke-linecap': 'round', pathLength: 1, 'stroke-dasharray': 1 });
      const tick = add(svg, 'path', { d: `M620 ${y - 12}l5 5 11-12`, fill: 'none', stroke: accent,
        'stroke-width': 2.5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', pathLength: 1, 'stroke-dasharray': 1 });
      let previous = -1;

      return (ms, fade) => {
        const elapsed = ms - release;
        const pasted = elapsed >= duration;
        // The original refreshes every 500 ms, starting 397 ms after speech onset.
        const heard = ms - start - lag;
        const sample = Math.floor(heard / refresh) * refresh;
        const count = pasted ? wordCount + 1 : clamp(1 + Math.floor(sample * wordCount / (release - start)), 0, wordCount);
        if (count !== previous) {
          previous = count;
          const [a, b] = pasted ? clean : lines.map((line, i) =>
            line.slice(0, Math.max(0, count - i * lines[0].length)).join(zh ? '' : ' '));
          first.textContent = a;
          last.textContent = b;
          (b ? last : first).appendChild(cursor);
          for (const line of [first, last]) set(line, { fill: pasted ? ink : '#474c51', 'font-weight': pasted ? 500 : 400 });
        }
        set(cursor, { opacity: pasted ? 0.65 + 0.35 * Math.cos((elapsed - duration) / 160) : elapsed < 0 ? 1 : 0 });
        set(words, { opacity: fade });
        set(ring, { opacity: elapsed >= 0 && !pasted ? 1 : 0 });
        set(arc, { 'stroke-dashoffset': 1 - clamp(elapsed / duration) });
        set(tick, { 'stroke-dashoffset': 1 - outCubic((elapsed - duration) / 150), opacity: pasted ? fade : 0 });
        const state = elapsed < 0 ? (zh ? '上屏耗时' : 'Time to paste')
          : pasted ? (zh ? '已上屏' : 'Pasted') : (zh ? '润色中…' : 'Cleaning up…');
        if (status.textContent !== state) status.textContent = state;
        set(status, { opacity: fade });
      };
    }

    const before = row(159, 397, 1970, muted, 500);
    const after = row(255, 83, 270, green);
    runClock(fig, period, (t) => {
      const ms = Math.round(t * 1000);
      const pressed = ms >= start && ms < release;
      const fade = 1 - smooth((t - 10.1) / 0.6);
      const travel = outCubic((ms - start) / 90) - outCubic((ms - release) / 130);
      set(key, { transform: `translate(0 ${3 * travel})` });
      set(cap, { fill: pressed ? ink : 'white', stroke: pressed ? ink : '#c4c8c1' });
      set(fn, { fill: pressed ? 'white' : ink });
      const action = ms < start ? (zh ? '按住说话' : 'Hold to talk')
        : pressed ? (zh ? '说话中' : 'Speaking') : (zh ? '已松开' : 'Released');
      if (phase.textContent !== action) phase.textContent = action;
      const x = 168 + 444 * clamp((ms - start) / (release - start)) * fade;
      set(veil, { x, width: 612 - x });
      set(head, { x, opacity: travel });
      const time = ms < release ? Math.max(0, ms - start) : Math.min(ms - release, 1970);
      clock.textContent = (ms < release ? '' : '+') + (time / 1000).toFixed(2) + unit;
      set(clock, { opacity: fade });
      before(ms, fade);
      after(ms, fade);
    });
  }

  function init() {
    document.querySelectorAll('[data-v2-tabs]').forEach(initTabs);
    document.querySelectorAll('[data-v2-suite]').forEach(initSuite);
    document.querySelectorAll('.article-prose table').forEach(initTable);
    if (!REDUCE) {
      document.querySelectorAll('figure[data-anim="swarm"]').forEach(animateSwarm);
      document.querySelectorAll('figure[data-anim="switch"]').forEach(animateSwitch);
      document.querySelectorAll('figure[data-anim="trace"]').forEach(animateTrace);
      document.querySelectorAll('figure[data-anim="dictation"]').forEach(animateDictation);
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
