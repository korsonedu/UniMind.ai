'use strict';

(() => {
  /* =========================================================
     1. Figure 1: Parallel Animated Data-Flow Architecture
     ========================================================= */
  const COLORS = {
    rust: '#a1442c',
    ochre: '#a16f35',
    slate: '#4b6c8a',
    sage: '#427052',
    legacyLine: '#cfa094',
    unimindLine: '#8fb49c',
  };

  const legacyStage = document.querySelector('#legacy-flow');
  const legacyCanvas = document.querySelector('#legacy-canvas');
  const unimindStage = document.querySelector('#unimind-flow');
  const unimindCanvas = document.querySelector('#unimind-canvas');
  const archFigure = document.querySelector('#arch-figure');
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');

  let legacyPaths = [];
  let unimindPaths = [];
  let isVisible = true;
  let rafId = 0;

  function relBox(el, parentRect) {
    const r = el.getBoundingClientRect();
    return {
      l: r.left - parentRect.left,
      r: r.right - parentRect.left,
      t: r.top - parentRect.top,
      b: r.bottom - parentRect.top,
      cx: r.left + r.width / 2 - parentRect.left,
      cy: r.top + r.height / 2 - parentRect.top,
      w: r.width,
      h: r.height,
    };
  }

  function sampleCubic(p0, p1, p2, p3, steps = 28) {
    const pts = [];
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      const mt = 1 - t;
      const x = mt * mt * mt * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t * t * t * p3[0];
      const y = mt * mt * mt * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t * t * t * p3[1];
      pts.push([x, y]);
    }
    return buildPolyline(pts);
  }

  function buildPolyline(pts) {
    const segs = [];
    let total = 0;
    for (let i = 1; i < pts.length; i++) {
      const len = Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
      segs.push(len);
      total += len;
    }
    return { pts, segs, total };
  }

  function pointAlong(poly, dist) {
    let d = Math.max(0, Math.min(poly.total, dist));
    for (let i = 0; i < poly.segs.length; i++) {
      if (d <= poly.segs[i] || i === poly.segs.length - 1) {
        const f = poly.segs[i] ? d / poly.segs[i] : 0;
        const a = poly.pts[i];
        const b = poly.pts[i + 1];
        return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
      }
      d -= poly.segs[i];
    }
    return poly.pts[poly.pts.length - 1];
  }

  function drawArrowhead(ctx, from, to, color, alpha, size = 5.5) {
    const angle = Math.atan2(to[1] - from[1], to[0] - from[0]);
    ctx.save();
    ctx.strokeStyle = color;
    ctx.globalAlpha = alpha;
    ctx.lineWidth = 1.4;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.moveTo(to[0] - size * Math.cos(angle - 0.52), to[1] - size * Math.sin(angle - 0.52));
    ctx.lineTo(to[0], to[1]);
    ctx.lineTo(to[0] - size * Math.cos(angle + 0.52), to[1] - size * Math.sin(angle + 0.52));
    ctx.stroke();
    ctx.restore();
  }

  function buildLegacyPaths() {
    if (!legacyStage) return;
    const rect = legacyStage.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;

    const get = (k) => {
      const el = legacyStage.querySelector(`[data-leg="${k}"]`);
      return el ? relBox(el, rect) : null;
    };
    const in1 = get('in1');
    const in2 = get('in2');
    const in3 = get('in3');
    const prompt = get('prompt');
    const llm = get('llm');
    const r1 = get('r1');
    const r2 = get('r2');
    const r3 = get('r3');
    const out = get('out');
    if (!in1 || !prompt || !llm || !r1 || !out) return;

    const paths = [];
    // Inputs -> Prompt (converging)
    [in1, in2, in3].forEach((src, i) => {
      const tx = prompt.cx + (i - 1) * 34;
      const midY = (src.b + prompt.t) / 2;
      paths.push({
        poly: sampleCubic([src.cx, src.b], [src.cx, midY], [tx, midY], [tx, prompt.t - 2]),
        color: COLORS.legacyLine,
        dotColor: COLORS.rust,
        width: 1.35,
        speed: 0.042,
        dots: 1,
        phase: i * 0.33,
        arrow: true,
      });
    });

    // Prompt -> LLM
    paths.push({
      poly: buildPolyline([[prompt.cx, prompt.b], [llm.cx, llm.t - 2]]),
      color: COLORS.rust,
      dotColor: COLORS.rust,
      width: 1.7,
      speed: 0.055,
      dots: 2,
      phase: 0.1,
      arrow: true,
    });

    // LLM -> Risks (diverging)
    [r1, r2, r3].forEach((dst, i) => {
      const sx = llm.cx + (i - 1) * 34;
      const midY = (llm.b + dst.t) / 2;
      paths.push({
        poly: sampleCubic([sx, llm.b], [sx, midY], [dst.cx, midY], [dst.cx, dst.t - 2]),
        color: COLORS.legacyLine,
        dotColor: COLORS.rust,
        width: 1.35,
        speed: 0.044,
        dots: 1,
        phase: 0.2 + i * 0.28,
        arrow: true,
      });
    });

    // Risks -> Output (converging dashed)
    [r1, r2, r3].forEach((src, i) => {
      const tx = out.cx + (i - 1) * 32;
      const midY = (src.b + out.t) / 2;
      paths.push({
        poly: sampleCubic([src.cx, src.b], [src.cx, midY], [tx, midY], [tx, out.t - 2]),
        color: COLORS.legacyLine,
        dotColor: COLORS.ochre,
        width: 1.2,
        dashed: true,
        speed: 0.036,
        dots: 1,
        phase: i * 0.3,
        arrow: true,
      });
    });

    legacyPaths = paths;
  }

  function buildUnimindPaths() {
    if (!unimindStage) return;
    const rect = unimindStage.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;

    const get = (k) => {
      const el = unimindStage.querySelector(`[data-uni="${k}"]`);
      return el ? relBox(el, rect) : null;
    };
    const l1 = get('l1');
    const l2 = get('l2');
    const l3 = get('l3');
    const l4 = get('l4');
    const s1 = get('s1');
    const s2 = get('s2');
    const s3 = get('s3');
    const s4 = get('s4');
    const spine = get('spine');
    if (!l1 || !l2 || !l3 || !l4 || !s1 || !s4 || !spine) return;

    const paths = [];

    // 1. Bottom-to-top layered projection: L1 -> L2 -> L3 -> L4
    const upPairs = [
      [l1, l2, COLORS.rust, 0.0],
      [l2, l3, COLORS.ochre, 0.25],
      [l3, l4, COLORS.slate, 0.5],
    ];
    upPairs.forEach(([bot, top, color, phase]) => {
      paths.push({
        poly: buildPolyline([[bot.cx, bot.t], [top.cx, top.b + 2]]),
        color,
        dotColor: color,
        width: 1.85,
        speed: 0.052,
        dots: 2,
        phase,
        arrow: true,
      });
    });

    // 2. Horizontal connectors between L1–L4 and ULE Runtime Spine
    const hPairs = [
      [l4, s4, COLORS.sage, 0.1, false],
      [l3, s3, COLORS.slate, 0.35, false],
      [l2, s2, COLORS.ochre, 0.6, false],
      [l1, s1, COLORS.rust, 0.85, true],
    ];
    hPairs.forEach(([layer, sp, color, phase, reverse]) => {
      const y = (layer.cy + sp.cy) / 2;
      const startX = reverse ? spine.l : layer.r;
      const endX = reverse ? layer.r + 2 : spine.l - 2;
      paths.push({
        poly: buildPolyline([[startX, y], [endX, y]]),
        color: COLORS.unimindLine,
        dotColor: color,
        width: 1.4,
        speed: 0.048,
        dots: 1,
        phase,
        arrow: true,
      });
    });

    // 3. Feedback loop along the channel: L4 -> down channel -> L1 (verified writeback)
    const gapX1 = l1.r + (spine.l - l1.r) * 0.36;
    paths.push({
      poly: buildPolyline([
        [l4.r, l4.cy + 10],
        [gapX1, l4.cy + 10],
        [gapX1, l1.cy - 10],
        [l1.r + 2, l1.cy - 10],
      ]),
      color: 'rgba(161, 68, 44, 0.42)',
      dotColor: COLORS.rust,
      width: 1.5,
      speed: 0.058,
      dots: 3,
      phase: 0.15,
      arrow: true,
    });

    // 4. Direct 1->4 compile shortcut along the outer channel: L1 -> up channel -> L4
    const gapX2 = l1.r + (spine.l - l1.r) * 0.68;
    paths.push({
      poly: buildPolyline([
        [l1.r, l1.cy + 8],
        [gapX2, l1.cy + 8],
        [gapX2, l4.cy - 10],
        [l4.r + 2, l4.cy - 10],
      ]),
      color: 'rgba(66, 112, 82, 0.48)',
      dotColor: COLORS.sage,
      width: 1.45,
      dashed: true,
      speed: 0.072,
      dots: 2,
      phase: 0.55,
      arrow: true,
    });

    unimindPaths = paths;
  }

  function renderCanvas(canvas, stage, paths, time) {
    if (!canvas || !stage) return;
    const rect = stage.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const pw = Math.round(rect.width * dpr);
    const ph = Math.round(rect.height * dpr);
    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);

    paths.forEach((p) => {
      const { pts, total } = p.poly;
      if (total < 2) return;

      // Base line
      ctx.save();
      ctx.strokeStyle = p.color;
      ctx.lineWidth = p.width;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      if (p.dashed) ctx.setLineDash([4, 4]);
      ctx.beginPath();
      pts.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
      ctx.stroke();
      ctx.restore();

      // Arrowhead
      if (p.arrow && pts.length >= 2) {
        drawArrowhead(ctx, pts[pts.length - 2], pts[pts.length - 1], p.color, 0.9);
      }

      // Animated fine pinpoint light pulses
      if (!reducedMotion.matches && p.dots > 0) {
        for (let k = 0; k < p.dots; k++) {
          const frac = ((time * p.speed) / Math.max(40, total) + p.phase + k / p.dots) % 1;
          const [x, y] = pointAlong(p.poly, frac * total);
          ctx.save();
          // Subtle soft outer halo
          ctx.fillStyle = p.dotColor;
          ctx.globalAlpha = 0.2;
          ctx.beginPath();
          ctx.arc(x, y, 2.7, 0, Math.PI * 2);
          ctx.fill();
          // Crisp fine light point
          ctx.globalAlpha = 0.92;
          ctx.beginPath();
          ctx.arc(x, y, 1.35, 0, Math.PI * 2);
          ctx.fill();
          // Bright pinpoint center
          ctx.fillStyle = '#fffdf9';
          ctx.globalAlpha = 0.85;
          ctx.beginPath();
          ctx.arc(x, y, 0.55, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
      }
    });
  }

  function layoutAll() {
    buildLegacyPaths();
    buildUnimindPaths();
    renderCanvas(legacyCanvas, legacyStage, legacyPaths, 0);
    renderCanvas(unimindCanvas, unimindStage, unimindPaths, 0);
  }

  function tick(time) {
    renderCanvas(legacyCanvas, legacyStage, legacyPaths, time);
    renderCanvas(unimindCanvas, unimindStage, unimindPaths, time);
    rafId = isVisible && !reducedMotion.matches ? requestAnimationFrame(tick) : 0;
  }

  function syncAnimation() {
    cancelAnimationFrame(rafId);
    if (isVisible && !reducedMotion.matches) {
      rafId = requestAnimationFrame(tick);
    } else {
      rafId = 0;
      renderCanvas(legacyCanvas, legacyStage, legacyPaths, 0);
      renderCanvas(unimindCanvas, unimindStage, unimindPaths, 0);
    }
  }

  if (legacyStage && unimindStage) {
    const ro = new ResizeObserver(layoutAll);
    ro.observe(legacyStage);
    ro.observe(unimindStage);
    if (archFigure) {
      new IntersectionObserver(([entry]) => {
        isVisible = entry.isIntersecting;
        syncAnimation();
      }).observe(archFigure);
    }
    reducedMotion.addEventListener('change', syncAnimation);
    layoutAll();
    syncAnimation();
  }

  /* =========================================================
     2. Section 1: Interactive Case Study Tabs
     ========================================================= */
  const caseTabs = document.querySelectorAll('#case-showcase [role="tab"]');
  const casePanels = document.querySelectorAll('#case-showcase [data-case-panel]');
  caseTabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      const id = tab.dataset.case;
      caseTabs.forEach((t) => {
        const active = t === tab;
        t.classList.toggle('is-active', active);
        t.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      casePanels.forEach((panel) => {
        const match = panel.dataset.casePanel === id;
        panel.hidden = !match;
        panel.classList.toggle('is-active', match);
      });
    });
  });

  /* =========================================================
     3. Left-Margin Progress Rail & Frosted TOC Backdrop
     ========================================================= */
  const tocRail = document.querySelector('#toc-rail');
  const tocBackdrop = document.querySelector('#toc-backdrop');
  const tocIndicator = document.querySelector('#toc-indicator');
  const tocLinks = [...document.querySelectorAll('.toc-list a')];

  if (tocRail && tocBackdrop) {
    const open = () => tocBackdrop.classList.add('is-open');
    const close = () => tocBackdrop.classList.remove('is-open');
    tocRail.addEventListener('mouseenter', open);
    tocRail.addEventListener('mouseleave', close);
    tocRail.addEventListener('focusin', open);
    tocRail.addEventListener('focusout', (e) => {
      if (!tocRail.contains(e.relatedTarget)) close();
    });
    tocLinks.forEach((link) => link.addEventListener('click', close));
  }

  const sections = tocLinks
    .map((link) => document.querySelector(link.getAttribute('href')))
    .filter(Boolean);

  function syncToc() {
    if (!sections.length) return;
    const scrollY = window.scrollY + 180;
    let activeIdx = 0;
    sections.forEach((sec, idx) => {
      if (sec.offsetTop <= scrollY) activeIdx = idx;
    });
    tocLinks.forEach((link, idx) => link.classList.toggle('is-active', idx === activeIdx));
    if (tocIndicator) {
      const maxTravel = 220 - 28;
      const ratio = sections.length > 1 ? activeIdx / (sections.length - 1) : 0;
      tocIndicator.style.transform = `translateY(${Math.round(ratio * maxTravel)}px)`;
    }
  }

  window.addEventListener('scroll', syncToc, { passive: true });
  window.addEventListener('resize', syncToc, { passive: true });
  syncToc();

  /* =========================================================
     4. Scroll-Triggered Editorial Reveal Animations
     ========================================================= */
  const reveals = document.querySelectorAll('.reveal');
  if (reveals.length) {
    if (reducedMotion.matches || !('IntersectionObserver' in window)) {
      reveals.forEach((el) => el.classList.add('is-visible'));
    } else {
      const revealObs = new IntersectionObserver((entries, obs) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add('is-visible');
            obs.unobserve(entry.target);
          }
        });
      }, { rootMargin: '0px 0px -48px 0px', threshold: 0.06 });
      reveals.forEach((el) => revealObs.observe(el));
    }
  }

  /* Expose layout refresh for i18n language switches */
  window.refreshArchDiagram = () => requestAnimationFrame(layoutAll);
})();
