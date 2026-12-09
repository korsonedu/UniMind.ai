'use strict';

(() => {
  const chartStatus = document.querySelector('#chart-status');
  const palette = getComputedStyle(document.documentElement);
  const COLOR_ACCENT = palette.getPropertyValue('--accent').trim() || '#a1442c';
  const COLOR_BASELINE = palette.getPropertyValue('--subtle').trim() || '#706c64';
  const COLOR_RULE = palette.getPropertyValue('--rule').trim() || '#e6e1d8';
  const COLOR_INK = palette.getPropertyValue('--ink').trim() || '#1a1917';

  const seriesMeta = [
    { name: '分阶段检索与重排', color: COLOR_BASELINE },
    { name: 'UniMind.ai 全库直出', color: COLOR_ACCENT },
  ];
  const getLang = () => (window.reportLang === 'en' ? 'en' : 'zh');
  const getTutoringNames = () => (getLang() === 'en' ? ['Bare Flash', 'UniMind.ai'] : ['裸 Flash', 'UniMind.ai 小宇']);
  const getEediNames = () => (getLang() === 'en' ? ['Staged Retrieval', 'UniMind.ai Direct'] : ['分阶段检索与重排', 'UniMind.ai 全库直出']);
  const percent = (value) => `${value.toFixed(2)}%`;
  const redrawFns = [];

  function showTooltip(container, text, clientX, clientY, announce = false) {
    const tip = container.querySelector('.chart-tooltip');
    if (!tip) return;
    const bounds = container.getBoundingClientRect();
    tip.textContent = text;
    tip.hidden = false;
    const left = Math.max(8, Math.min(clientX - bounds.left + 10, bounds.width - tip.offsetWidth - 10));
    const top = Math.max(8, clientY - bounds.top - tip.offsetHeight - 10);
    tip.style.left = `${left}px`;
    tip.style.top = `${top}px`;
    if (announce && chartStatus) chartStatus.textContent = text;
  }

  function hideTooltip(container) {
    const tip = container?.querySelector('.chart-tooltip');
    if (tip) tip.hidden = true;
  }

  /* KPI Vertical Bar Hover & Keyboard Tooltips */
  for (const bar of document.querySelectorAll('.kpi-bar')) {
    const frame = bar.closest('.breakout-card');
    if (!frame) continue;
    const show = (announce) => {
      const tipText = (getLang() === 'en' ? bar.dataset.tipEn : bar.dataset.tipZh)
        || (bar.getAttribute('aria-label') || '').replace('。', '\n');
      const rect = bar.getBoundingClientRect();
      showTooltip(frame, tipText, rect.left + rect.width / 2, rect.top, announce);
    };
    bar.addEventListener('pointerenter', () => show(false));
    bar.addEventListener('pointerleave', () => { if (!bar.matches(':focus-visible')) hideTooltip(frame); });
    bar.addEventListener('focus', () => show(true));
    bar.addEventListener('click', () => show(true));
    bar.addEventListener('blur', () => hideTooltip(frame));
    bar.addEventListener('keydown', ({ key }) => { if (key === 'Escape') hideTooltip(frame); });
  }

  /* Sand.ai-Style Light Paper Line Chart Engine */
  function lineChart(id, ticks, series, describe, options = {}) {
    const { roc = false, callout = null } = options;
    const canvas = document.querySelector(`#${id}`);
    if (!canvas) return;
    const frame = canvas.closest('.chart-panel');
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const minX = ticks[0].x;
    const maxX = ticks[ticks.length - 1].x;
    let xCoord, yCoord;
    let active = null;
    let activeSeries = 0;

    function draw() {
      const { width, height } = canvas.getBoundingClientRect();
      if (width < 10 || height < 10) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const pw = Math.round(width * dpr);
      const ph = Math.round(height * dpr);
      if (canvas.width !== pw || canvas.height !== ph) {
        canvas.width = pw;
        canvas.height = ph;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      const left = 42;
      const right = width - 22;
      const top = 16;
      const bottom = height - 28;
      xCoord = (v) => left + (v - minX) * (right - left) / (maxX - minX);
      yCoord = (v) => bottom - (v / 100) * (bottom - top);

      /* Horizontal grid lines & Y ticks */
      ctx.strokeStyle = COLOR_RULE;
      ctx.fillStyle = COLOR_BASELINE;
      ctx.font = '11px ui-monospace, SFMono-Regular, Menlo, monospace';
      ctx.textBaseline = 'middle';
      ctx.textAlign = 'right';
      ctx.lineWidth = 1;
      ctx.setLineDash([]);

      for (const v of [0, 25, 50, 75, 100]) {
        const y = yCoord(v);
        ctx.beginPath();
        ctx.moveTo(left, y);
        ctx.lineTo(right, y);
        ctx.stroke();
        ctx.fillText(`${v}%`, left - 7, y);
      }

      /* X ticks */
      ctx.textAlign = 'center';
      ticks.forEach(({ x, label }) => ctx.fillText(label, xCoord(x), bottom + 15));

      /* ROC diagonal baseline */
      if (roc) {
        ctx.save();
        ctx.setLineDash([3, 4]);
        ctx.strokeStyle = '#d3ccc0';
        ctx.beginPath();
        ctx.moveTo(xCoord(0), yCoord(0));
        ctx.lineTo(xCoord(100), yCoord(100));
        ctx.stroke();
        ctx.restore();
      }

      /* Optional Sand.ai-style dashed bracket callout */
      if (callout) {
        const cx = xCoord(callout.x);
        const yTop = yCoord(callout.yHigh);
        const yBot = yCoord(callout.yLow);
        const labelText = typeof callout.text === 'function' ? callout.text() : callout.text;
        ctx.save();
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = 'rgba(161, 68, 44, 0.55)';
        ctx.lineWidth = 1.25;
        ctx.beginPath();
        ctx.moveTo(cx - 8, yTop);
        ctx.lineTo(cx - 8, yBot);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = COLOR_ACCENT;
        ctx.font = '600 11px MiSans, -apple-system, BlinkMacSystemFont, PingFang SC, sans-serif';
        ctx.textAlign = 'right';
        ctx.fillText(labelText, cx - 2, yTop - 16);
        ctx.restore();
      }

      /* Active hover crosshair */
      if (active !== null) {
        const x = xCoord(roc ? series[activeSeries].points[active].x : ticks[active].x);
        ctx.save();
        ctx.setLineDash([3, 4]);
        ctx.strokeStyle = 'rgba(161, 68, 44, 0.42)';
        ctx.beginPath();
        ctx.moveTo(x, top);
        ctx.lineTo(x, bottom);
        ctx.stroke();
        ctx.restore();
      }

      /* Data series lines & markers */
      series.forEach(({ values, points, color, dotted }, sIdx) => {
        const coords = points || ticks.map(({ x }, i) => ({ x, y: values[i] }));
        ctx.save();
        ctx.setLineDash(dotted ? [5, 4] : []);
        ctx.strokeStyle = color;
        ctx.lineWidth = dotted ? 1.85 : 2.35;
        ctx.lineJoin = 'round';
        ctx.beginPath();
        coords.forEach(({ x, y }, i) => {
          if (i === 0) ctx.moveTo(xCoord(x), yCoord(y));
          else ctx.lineTo(xCoord(x), yCoord(y));
        });
        ctx.stroke();
        ctx.restore();

        coords.forEach(({ x, y }, i) => {
          const chosen = i === active && (!roc || sIdx === activeSeries);
          if (roc && !chosen) return;
          ctx.beginPath();
          ctx.fillStyle = chosen ? '#ffffff' : color;
          ctx.arc(xCoord(x), yCoord(y), chosen ? 5 : 3.4, 0, Math.PI * 2);
          ctx.fill();
          if (chosen) {
            ctx.lineWidth = 2.2;
            ctx.strokeStyle = color;
            ctx.stroke();
          }
        });
      });

      /* Inline ROC AUC badge */
      if (roc) {
        ctx.save();
        ctx.font = '600 11.5px ui-monospace, SFMono-Regular, Menlo, monospace';
        ctx.textAlign = 'right';
        ctx.fillStyle = COLOR_ACCENT;
        ctx.fillText('Memorix AUC 0.8443', right - 8, bottom - 28);
        ctx.fillStyle = COLOR_BASELINE;
        ctx.fillText('GPT-6.2 Sol 0.8164', right - 8, bottom - 12);
        ctx.restore();
      }
    }

    function select(index, announce = false, sIdx = activeSeries) {
      active = index;
      activeSeries = sIdx;
      draw();
      const { left, top } = canvas.getBoundingClientRect();
      const pt = roc
        ? series[sIdx].points[index]
        : { x: ticks[index].x, y: Math.max(...series.map(({ values }) => values[index])) };
      showTooltip(frame, describe(index, sIdx), left + xCoord(pt.x), top + yCoord(pt.y), announce);
    }

    function clear() {
      active = null;
      draw();
      hideTooltip(frame);
    }

    function underPointer(event) {
      const bounds = canvas.getBoundingClientRect();
      const x = event.clientX - bounds.left;
      const y = event.clientY - bounds.top;
      let point = 0;
      let line = 0;
      let dist = Infinity;
      const candidates = roc ? series.map(({ points }) => points) : [ticks];
      candidates.forEach((pts, sIdx) => pts.forEach((pos, idx) => {
        const gap = roc
          ? Math.hypot(xCoord(pos.x) - x, yCoord(pos.y) - y)
          : Math.abs(xCoord(pos.x) - x);
        if (gap < dist) {
          dist = gap;
          point = idx;
          line = sIdx;
        }
      }));
      if (roc && event.type === 'pointermove' && dist > 26) {
        if (active !== null) clear();
        return;
      }
      if (point !== active || line !== activeSeries || event.type === 'click') {
        select(point, event.type === 'click', line);
      }
    }

    canvas.addEventListener('pointermove', (e) => { if (e.pointerType !== 'touch') underPointer(e); });
    canvas.addEventListener('click', underPointer);
    canvas.addEventListener('pointerleave', () => { if (!canvas.matches(':focus-visible')) clear(); });
    canvas.addEventListener('focus', () => select(roc ? 1 : 0, true, 0));
    canvas.addEventListener('blur', clear);
    canvas.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') return clear();
      const horiz = ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key);
      const vert = roc && ['ArrowUp', 'ArrowDown'].includes(e.key);
      if (!horiz && !vert) return;
      e.preventDefault();
      if (vert) activeSeries = 1 - activeSeries;
      const last = (roc ? series[activeSeries].points : ticks).length - 1;
      let idx = active ?? 0;
      if (e.key === 'Home') idx = 0;
      if (e.key === 'End') idx = last;
      if (e.key === 'ArrowLeft') idx--;
      if (e.key === 'ArrowRight') idx++;
      select(Math.max(0, Math.min(last, idx)), true);
    });

    new ResizeObserver(clear).observe(canvas);
    redrawFns.push(draw);
    draw();
  }

  if (typeof benchmarkData === 'undefined') return;
  const { scale, coverage, roc, eediBars } = benchmarkData;

  /* Chart 1: TutorBench Coverage vs Threshold */
  lineChart(
    'tutor-coverage',
    coverage.thresholds.map((x) => ({ x, label: `${x}%` })),
    seriesMeta.map(({ color }, i) => ({
      color,
      dotted: i === 0,
      values: coverage.counts[i].map((c) => (c * 100) / coverage.total),
    })),
    (i) => {
      const en = getLang() === 'en';
      const head = en ? `Pass Threshold ${coverage.thresholds[i]}%` : `达标门槛 ${coverage.thresholds[i]}%`;
      return `${head}\n${getTutoringNames().map((name, j) => {
        const c = coverage.counts[j][i];
        return `${name}  ${percent((c * 100) / coverage.total)} (${c}/${coverage.total})`;
      }).join('\n')}`;
    },
    {
      callout: {
        x: 100,
        yHigh: (68 * 100) / 130,
        yLow: (51 * 100) / 130,
        text: () => (getLang() === 'en' ? '+17 items @ 100%' : '+17 题 @ 100%'),
      },
    }
  );

  /* Chart 2: XES3G5M ROC */
  lineChart(
    'roc',
    [0, 25, 50, 75, 100].map((x) => ({ x, label: `${x}%` })),
    seriesMeta.map(({ color }, i) => ({
      color,
      dotted: i === 0,
      points: roc.series[i].map(([fp, tp]) => ({
        x: (fp * 100) / roc.wrong,
        y: (tp * 100) / roc.correct,
      })),
    })),
    (i, j) => {
      const [fp, tp, threshold] = roc.series[j][i];
      const en = getLang() === 'en';
      const name = j === 0 ? (en ? 'Bare GPT‑6.2 Sol' : '裸 GPT‑6.2 Sol') : (en ? 'Memorix Research' : 'Memorix 研究配置');
      const th = threshold === null ? (en ? 'Origin' : '起点') : (en ? `Threshold ${Number(threshold).toFixed(3)}` : `判定阈值 ${Number(threshold).toFixed(3)}`);
      return en
        ? `${name}\n${th}\nFPR ${percent((fp * 100) / roc.wrong)} (${fp}/${roc.wrong})\nTPR ${percent((tp * 100) / roc.correct)} (${tp}/${roc.correct})`
        : `${name}\n${th}\n假阳性率 ${percent((fp * 100) / roc.wrong)}（${fp}/${roc.wrong}）\n真阳性率 ${percent((tp * 100) / roc.correct)}（${tp}/${roc.correct}）`;
    },
    { roc: true }
  );

  /* Chart 3: Eedi Catalog Scale Coverage */
  lineChart(
    'coverage',
    scale.sizes.map((size) => ({ x: Math.log10(size), label: String(size) })),
    [{ color: COLOR_ACCENT, values: scale.values }],
    (i) => (getLang() === 'en'
      ? `Catalog Size ${scale.sizes[i]}\nNatural Coverage ${scale.values[i]}% (${(scale.total * scale.values[i]) / 100}/${scale.total})`
      : `候选目录 ${scale.sizes[i]} 类\n自然覆盖率 ${scale.values[i]}%（${(scale.total * scale.values[i]) / 100}/${scale.total}）`)
  );

  /* Chart 4: Eedi Top 1 & Top 5 */
  const rankGroups = eediBars.slice(0, 2);
  lineChart(
    'rank',
    [{ x: 1, label: 'Top 1' }, { x: 5, label: 'Top 5' }],
    seriesMeta.map(({ color }, i) => ({
      color,
      dotted: i === 0,
      values: rankGroups.map(({ values }) => values[i]),
    })),
    (i) => {
      const names = getEediNames();
      return `${i === 0 ? 'Top 1' : 'Top 5'}\n${names.map((name, j) => {
        const { values, counts, total } = rankGroups[i];
        return `${name}  ${percent(values[j])} (${counts[j]}/${total})`;
      }).join('\n')}`;
    }
  );

  window.redrawCharts = () => redrawFns.forEach((fn) => fn());

  document.addEventListener('pointerdown', (e) => {
    for (const el of document.querySelectorAll('.chart-panel, .breakout-card')) {
      if (!el.contains(e.target)) hideTooltip(el);
    }
  });
})();
