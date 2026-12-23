import { englishLandingCopy, landingScreenshot } from './cinematicLandingEnglish';

const glow = (distance, spread) => Math.exp(-(distance * distance) / (2 * spread * spread));
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

const heroOpacity = shade => .022 + .91 * (shade / 11) ** 1.45;

function heroRenderer(original) {
  const canvas = original.cloneNode();
  const gl = canvas.getContext('webgl', { depth: false, antialias: false });
  if (!gl) return null;

  const program = gl.createProgram();
  const stages = [[gl.VERTEX_SHADER, `
    attribute vec4 grain;
    attribute float opacity;
    uniform vec3 viewport;
    uniform vec4 lens;
    uniform float time;
    varying float alpha;
    void main() {
      float drift = time * .16;
      bool narrow = viewport.x < 620.;
      vec2 pos = grain.xy;
      if (narrow) pos = vec2((pos.x - .24) * 1.19, pos.y * .75 + .26);
      else pos.y += max(0., .54 - grain.x) * .35;
      pos *= viewport.xy;
      float swell = grain.x * 8.5 + grain.y * 2.4 + grain.w * .76 - time * .32;
      float crossflow = grain.x * 12. - grain.y * 3. - grain.w * 5. + time * .44;
      float flow = min(viewport.y * .125, 106.) * clamp(.15 + (grain.x - .24) * 1.47, .15, 1.);
      pos += (flow * vec2(
        .29 * cos(swell) + .12 * sin(crossflow),
        .72 * sin(swell) + .25 * cos(crossflow)
      ) + vec2(3. * sin(grain.w + drift), 2.6 * cos(grain.w * 1.7 + drift))) * (narrow ? .82 : 1.);

      vec2 delta = pos - lens.xy;
      float dist = length(delta);
      if (lens.w > .015 && dist < lens.z) {
        float falloff = 1. - dist / lens.z;
        float press = falloff * falloff * lens.w;
        pos += (delta * (45. / max(14., dist)) + vec2(5., -8.)) * press;
      }
      float size = grain.z * viewport.z * (narrow ? .86 : 1.);
      gl_PointSize = max(1., size + .72);
      alpha = opacity * min(1., size * size * 1.5);
      gl_Position = vec4(pos.x / viewport.x * 2. - 1., 1. - pos.y / viewport.y * 2., 0., 1.);
    }
  `], [gl.FRAGMENT_SHADER, `
    precision mediump float;
    varying float alpha;
    void main() {
      float edge = length(gl_PointCoord - .5) * 2.;
      gl_FragColor = vec4(.855, .824, .780, alpha * (1. - smoothstep(.14, 1., edge)));
    }
  `]];
  for (const [type, source] of stages) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  gl.enable(gl.BLEND);
  gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  const viewport = gl.getUniformLocation(program, 'viewport');
  const lens = gl.getUniformLocation(program, 'lens');
  const animationTime = gl.getUniformLocation(program, 'time');
  const buffer = gl.createBuffer();
  original.replaceWith(canvas);

  let count = 0;
  return {
    canvas,
    load(groups) {
      const data = new Float32Array(groups.reduce((sum, group) => sum + group.length, 0) * 5);
      groups.forEach((group, shade) => {
        const alpha = heroOpacity(shade);
        for (const { x, y, size, phase } of group) {
          const offset = 5 * count++;
          data.set([x, y, size, phase, alpha], offset);
        }
      });
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      const grain = gl.getAttribLocation(program, 'grain');
      const opacity = gl.getAttribLocation(program, 'opacity');
      gl.enableVertexAttribArray(grain);
      gl.vertexAttribPointer(grain, 4, gl.FLOAT, false, 20, 0);
      gl.enableVertexAttribArray(opacity);
      gl.vertexAttribPointer(opacity, 1, gl.FLOAT, false, 20, 16);
    },
    resize() { gl.viewport(0, 0, canvas.width, canvas.height); },
    dispose() {
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
    },
    draw(width, height, time, x, y, radius, strength) {
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform3f(viewport, width, height, canvas.width / width);
      gl.uniform4f(lens, x, y, radius, strength);
      gl.uniform1f(animationTime, time);
      gl.drawArrays(gl.POINTS, 0, count);
    },
  };
}

function drawBelt(ctx, width, height, time, grains) {
  ctx.clearRect(0, 0, width, height);
  grains.forEach((group, shade) => {
    ctx.fillStyle = `rgba(246, 228, 201, ${heroOpacity(shade)})`;
    const step = width < 800 ? 3 : 1;
    for (let i = 0; i < group.length; i += step) {
      const point = group[i];
      const angle = point.angle + time * point.speed;
      const x = width * (.2 + .638 * point.radius * Math.cos(angle));
      if (x < 0) continue;
      const depth = point.radius * Math.sin(angle);
      const y = height * (.5 + .34 * depth + point.tilt * Math.sin(angle + point.node));
      const size = point.size * (1 + .24 * depth);
      if (size > 1.8) {
        ctx.beginPath();
        ctx.arc(x, y, size / 2, 0, Math.PI * 2);
        ctx.fill();
      } else ctx.fillRect(x, y, size, size);
    }
  });
}

/* Each frame carries the same grains through soft folds of varying thickness. */
function dustField(element, index, signal) {
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const scene = element.dataset.dust;
  const hero = scene === 'hero';
  const nebula = scene === 'loop';
  const belt = scene === 'finale';
  const renderer = hero ? heroRenderer(element) : null;
  const canvas = renderer?.canvas || element;
  const ctx = renderer ? null : canvas.getContext('2d');
  if (!renderer && !ctx) return;
  const animated = scene !== 'gallery';
  const tone = hero ? '218,210,199' : '213,208,199';
  const count = hero ? 49000 : nebula ? 22300 : belt ? 30000 : 9900;
  const grains = Array.from({ length: 12 }, () => []);
  let seed = 127 + index * 433;
  const random = () => {
    seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
    return seed / 4294967296;
  };

  for (let i = 0; i < count; i++) {
    const litFold = hero && i >= 29000;
    const u = litFold ? .23 + .82 * random() : random();
    const depth = random();
    const normal = Math.sqrt(-2 * Math.log(Math.max(.0001, random()))) * Math.cos(random() * Math.PI * 2);
    const detail = random();
    const grain = random();

    if (belt) {
      const radius = (depth < .12 ? .86 : depth < .86 ? 1 : 1.075) + normal * (.008 + .084 * grain ** 2);
      const shade = Math.floor(1 + 10.9 * detail ** 1.6);
      grains[shade].push({
        radius, angle: u * 2 * Math.PI, speed: .028 / radius ** 1.5,
        tilt: .085 * grain ** 3, node: random() * 2 * Math.PI,
        size: .37 + .72 * random() + 1.32 * detail ** 148,
      });
      continue;
    }

    let x, y, opacity, size;

    if (hero) {
      const main = litFold || depth < .65;
      const spine = .86 - .43 * u - .19 * Math.sin(Math.PI * u) + .13 * Math.sin(6 * u + .14);
      const fold = .93 - .45 * u + .21 * Math.sin(4 * u - .6);
      const width = main ? .042 + .115 * glow(u - .65, .27) : .025 + .077 * glow(u - .33, .24);
      const crest = glow(u - .62, .24) * .68 + glow(u - .88, .15) * .25;
      const crease = litFold || main && detail < .22;
      const spread = crease ? normal * .18 + (depth - .5) * 1.12 : normal;
      x = .24 + .94 * u + normal * width * (crease ? .08 : .26);
      y = (main ? spine : fold) + width * spread + (detail - .5) * (crease ? .018 : .051);
      opacity = (.15 + .77 * crest) * (main ? .94 : .56) * clamp((u + .02) * 5, 0, 1);
      opacity *= .53 + .47 * glow(normal, .85);
      if (crease) opacity *= .42 + 1.99 * glow(u - .64, .21) * (.77 + .23 * Math.sin(u * 35));
      size = .51 + detail * (crease ? 1 : .88);
    } else if (nebula) {
      x = u;
      y = normal * (.07 + .21 * depth) + .09 * Math.sin(depth * 8);
      opacity = (.36 + .82 * glow(normal, .92)) * (1 - .52 * depth);
      size = .46 + detail * .9;
    } else {
      const width = .045 + .15 * glow(u - .68, .23);
      x = .03 + .99 * u - normal * width * .24;
      y = .65 - .28 * u + .13 * Math.sin(5.8 * u - .5) + normal * width + (depth - .5) * .075;
      opacity = (.19 + .50 * glow(u - .70, .27)) * (.42 + .58 * glow(normal, .9));
      size = .44 + detail * .82;
    }

    // A few loose grains break the flow's edge.
    if (i % 14 === 0) {
      x = u;
      y = depth;
      opacity = hero ? (.06 + detail * .20) * (.2 + .8 * u) : .06 + detail * .31;
      size *= .7;
    }
    opacity *= (.26 + .74 * grain) * (.78 + .22 * Math.sin(72 * u + detail));
    const shade = clamp(Math.floor(opacity * 15), 0, grains.length - 1);
    grains[shade].push({ x, y, size, phase: hero || nebula ? depth : u * 9 + normal, glyph: detail > .994 ? ".·,'"[i % 4] : '' });
  }
  if (renderer) {
    renderer.load(grains);
    grains.length = 0;
  }

  let width = 0, height = 0, visible = false, time = 0;
  let targetX = -1000, targetY = -1000, pointerX = 0, pointerY = 0;
  let targetStrength = 0, strength = 0, moveTime = -Infinity;
  const area = canvas.parentElement;
  let cloudCenter = 0, cloudHeight = 0;

  function draw(frames = 1) {
    if (!width || !height) return;
    if (belt) return drawBelt(ctx, width, height, time, grains);
    const narrow = width < 620;
    const now = time;
    const radius = narrow ? 74 : 137;
    const follow = 1 - .76 ** frames;
    strength += (targetStrength - strength) * (1 - .915 ** frames);
    pointerX += (targetX - pointerX) * follow;
    pointerY += (targetY - pointerY) * follow;
    if (renderer) {
      renderer.draw(width, height, now, pointerX, pointerY, radius, strength);
      return;
    }
    ctx.clearRect(0, 0, width, height);
    const radiusSquared = radius * radius;
    const direction = now * .16;
    const flowAmplitude = Math.min(height * .125, 106);
    const mainScale = narrow ? (hero ? .82 : .86) : 1;

    const activeLens = strength > .015;
    ctx.font = '8px monospace';

    grains.forEach((group, shade) => {
      ctx.fillStyle = `rgba(${tone},${hero || nebula ? heroOpacity(shade) : .035 + shade * .057})`;
      for (let i = 0; i < group.length; i++) {
        const grain = group[i];
        let x = grain.x * width;
        let y = grain.y * height;
        if (hero) {
          if (narrow) {
            x = (x - width * .24) * 1.19;
            y = y * .75 + height * .26;
          } else {
            y += Math.max(0, .54 - grain.x) * height * .35;
          }
        }
        if (hero) {
          // Match the WebGL flow when the canvas falls back to 2D.
          const swell = grain.x * 8.5 + grain.y * 2.4 + grain.phase * .76 - now * .32;
          const crossflow = grain.x * 12 - grain.y * 3 - grain.phase * 5 + now * .44;
          const flow = flowAmplitude * clamp(.15 + (grain.x - .24) * 1.47, .15, 1);
          x += (flow * (.29 * Math.cos(swell) + .12 * Math.sin(crossflow)) + 3 * Math.sin(grain.phase + direction)) * mainScale;
          y += (flow * (.72 * Math.sin(swell) + .25 * Math.cos(crossflow)) + 2.6 * Math.cos(grain.phase * 1.7 + direction)) * mainScale;
        } else if (nebula) {
          const u = 1.16 * ((grain.x + now * (.016 + .009 * grain.phase)) % 1) - .08;
          const roll = u * 10 + grain.y * 3 - now * .28 + .72 * Math.sin(u * 5 + now * .12);
          const curl = u * 24 - grain.y * 4 + grain.phase * 2 + now * .23;
          x = width * (u + .035 * Math.cos(roll) + .015 * Math.sin(curl));
          y = cloudCenter + cloudHeight * (grain.y + .16 * Math.sin(roll) + .09 * Math.cos(curl));
        }
        if (activeLens) {
          const dx = x - pointerX;
          const dy = y - pointerY;
          const square = dx * dx + dy * dy;
          if (square < radiusSquared) {
            const distance = Math.sqrt(square);
            const press = (1 - distance / radius) ** 2 * strength;
            const push = 45 * press / Math.max(14, distance);
            x += dx * push + 5 * press;
            y += dy * push - 8 * press;
          }
        }
        if (!hero && grain.glyph && shade > 2) {
          ctx.fillText(grain.glyph, x, y);
        } else {
          const size = grain.size * mainScale;
          ctx.fillRect(x, y, size, size * (hero ? .84 : .86));
        }
      }
    });
  }

  const sizeObserver = new ResizeObserver(() => {
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    if (nebula) {
      const top = area.querySelector('.loop-heading').getBoundingClientRect().bottom;
      const bottom = area.querySelector('.loop-steps').getBoundingClientRect().top;
      cloudCenter = (top + bottom) / 2 - canvas.getBoundingClientRect().top;
      cloudHeight = bottom - top;
    }
    const resolution = Math.min(devicePixelRatio || 1, 1.65);
    canvas.width = Math.round(width * resolution);
    canvas.height = Math.round(height * resolution);
    if (renderer) renderer.resize();
    else ctx.setTransform(resolution, 0, 0, resolution, 0, 0);
    draw();
  });
  sizeObserver.observe(canvas);
  signal.addEventListener('abort', () => {
    sizeObserver.disconnect();
    renderer?.dispose();
  }, { once: true });
  if (!animated) return;
  if (belt) {
    const resetView = () => {
      canvas.style.removeProperty('--orbit-yaw');
      canvas.style.removeProperty('--orbit-pitch');
    };
    area.addEventListener('pointermove', event => {
      if (event.pointerType !== 'mouse' || reducedMotion.matches) return;
      const box = area.getBoundingClientRect();
      const x = (event.clientX - box.left) / box.width - .5;
      const y = (event.clientY - box.top) / box.height - .5;
      canvas.style.setProperty('--orbit-yaw', `${x * 10}deg`);
      canvas.style.setProperty('--orbit-pitch', `${-y * 6}deg`);
    }, { passive: true, signal });
    area.addEventListener('pointerleave', resetView, { signal });
    reducedMotion.addEventListener('change', resetView, { signal });
  }
  if (hero) {
    area.addEventListener('pointermove', event => {
      if (event.pointerType !== 'mouse' || reducedMotion.matches) return;
      const box = canvas.getBoundingClientRect();
      targetX = event.clientX - box.left;
      targetY = event.clientY - box.top;
      if (strength < .025) {
        pointerX = targetX;
        pointerY = targetY;
      }
      targetStrength = 1;
      moveTime = performance.now();
    }, { passive: true, signal });
  }

  let frame = 0, previous = 0;
  function tick(now) {
    frame = 0;
    if (renderer || now - previous >= 30) {
      const elapsed = previous ? Math.min(55, now - previous) : 0;
      time += elapsed / 1000;
      previous = now;
      if (now - moveTime > 1500) targetStrength = 0;
      draw(renderer ? elapsed * .03 : 1);
    }
    sync();
  }
  function sync() {
    if (!signal.aborted && visible && !document.hidden && !reducedMotion.matches) {
      if (!frame) frame = requestAnimationFrame(tick);
    } else {
      cancelAnimationFrame(frame);
      frame = 0;
    }
  }
  const visibilityObserver = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    sync();
  });
  visibilityObserver.observe(area);
  signal.addEventListener('abort', () => {
    visibilityObserver.disconnect();
    cancelAnimationFrame(frame);
  }, { once: true });
  document.addEventListener('visibilitychange', sync, { signal });
  reducedMotion.addEventListener('change', () => {
    if (reducedMotion.matches) {
      time = 0;
      strength = targetStrength = 0;
      draw();
    }
    sync();
  }, { signal });
}

export function mountCinematicLanding(root, english) {
  const controller = new AbortController();
  const { signal } = controller;
  const copy = (source, values = {}) => {
    const text = english ? englishLandingCopy[source] ?? source : source;
    return text.replace(/\{(\w+)\}/g, (_, key) => String(values[key] ?? ''));
  };
  root.querySelectorAll('[data-dust]').forEach((canvas, index) => dustField(canvas, index, signal));
  const initialHash = location.hash.slice(1);
  const initialScroll = initialHash ? requestAnimationFrame(() => {
    root.querySelector(`#${CSS.escape(initialHash)}`)?.scrollIntoView();
  }) : 0;

  const gallery = root.querySelector('.gallery-stage');
  const galleryTitle = root.querySelector('#gallery-title');
  const galleryCaption = root.querySelector('#gallery-caption');
  const galleryImage = gallery.querySelector('.gallery-image');
  const galleryFigure = gallery.querySelector('.gallery-figure');
  const demoStage = gallery.querySelector('.gallery-demos');
  const galleryModes = gallery.querySelector('.gallery-modes');
  const galleryViews = [...galleryModes.querySelectorAll('[data-view]')];
  const sceneButtons = [...root.querySelectorAll('[data-work]')];
  const demos = [...demoStage.querySelectorAll('[data-demo]')];

  function setGalleryView(view) {
    galleryFigure.hidden = view !== 'screen';
    demoStage.hidden = view !== 'demo';
    galleryViews.forEach(button => button.setAttribute('aria-pressed', String(button.dataset.view === view)));
  }

  sceneButtons.forEach(button => {
    button.addEventListener('click', () => {
      const key = button.dataset.work;
      if (key === gallery.dataset.active) return;
      gallery.dataset.active = key;
      galleryTitle.textContent = button.dataset.headline;
      galleryCaption.textContent = button.dataset.caption;
      galleryImage.src = landingScreenshot(key, english);
      galleryImage.alt = copy('{scene}的产品界面', { scene: button.lastChild.textContent.trim() });
      sceneButtons.forEach(option => option.setAttribute('aria-pressed', String(option === button)));
      demos.forEach(demo => { demo.hidden = demo.dataset.demo !== key; });
      galleryModes.hidden = !demos.some(demo => !demo.hidden);
      setGalleryView('screen');
    }, { signal });
  });
  galleryViews.forEach(button => button.addEventListener('click', () => setGalleryView(button.dataset.view), { signal }));

  root.querySelectorAll('.principle-options, .audience-options').forEach(group => {
    const buttons = [...group.querySelectorAll('[aria-controls]')];
    buttons.forEach(button => {
      button.addEventListener('click', () => {
        buttons.forEach(option => {
          const selected = option === button;
          option.setAttribute('aria-pressed', String(selected));
          root.querySelector(`#${option.getAttribute('aria-controls')}`).hidden = !selected;
        });
      }, { signal });
    });
  });

  const titles = { mac: 'macOS', windows: 'Windows', android: 'Android' };
  const download = root.querySelector('#download-link');
  const retry = root.querySelector('#download-retry');
  const osButtons = [...root.querySelectorAll('[data-os]')];
  let platform = /Android/i.test(navigator.userAgent) ? 'android' : /Windows/i.test(navigator.userAgent) ? 'windows' : 'mac';
  let release;
  function selectOS() {
    osButtons.forEach(button => button.setAttribute('aria-pressed', String(button.dataset.os === platform)));
    const url = platform === 'android' ? release?.android?.url : release?.packages?.[platform];
    if (url) download.href = url;
    else download.removeAttribute('href');
    download.setAttribute('aria-disabled', String(!url));
    download.textContent = url ? copy('下载 {platform} 版', { platform: titles[platform] }) : copy(release ? '暂无对应安装包' : '获取最新版本…');
  }
  async function loadRelease() {
    download.hidden = false;
    retry.hidden = true;
    try {
      const response = await fetch(`${import.meta.env.VITE_API_URL || '/api'}/desktop-release/`, { signal, cache: 'no-store' });
      if (!response.ok) throw new Error('Release unavailable');
      release = await response.json();
      if (!signal.aborted) selectOS();
    } catch {
      if (!signal.aborted) {
        download.hidden = true;
        retry.hidden = false;
      }
    }
  }
  osButtons.forEach(button => button.addEventListener('click', () => {
    platform = button.dataset.os;
    selectOS();
  }, { signal }));
  retry.addEventListener('click', loadRelease, { signal });
  selectOS();
  void loadRelease();

  root.querySelectorAll('#schedule-list .schedule-slot').forEach(btn => {
    btn.addEventListener('click', () => {
      root.querySelectorAll('#schedule-list .schedule-slot').forEach(b => b.classList.remove('is-active'));
      btn.classList.add('is-active');
    }, { signal });
  });

  /* Bond Curve + Live ASCII Readout */
  (() => {
    const slider = root.querySelector('#yield-slider');
    const yieldVal = root.querySelector('#yield-val');
    const asciiBox = root.querySelector('#bond-ascii');
    const cap = root.querySelector('#bond-caption');
    const l3 = root.querySelector('#bond-line-3');
    const l10 = root.querySelector('#bond-line-10');
    const a10 = root.querySelector('#bond-area-10');
    const cur = root.querySelector('#bond-cursor');
    const d3 = root.querySelector('#bond-dot-3');
    const d10 = root.querySelector('#bond-dot-10');

    const price = (ytm, yrs) => {
      const r = ytm / 100;
      let pv = 0;
      for (let t = 1; t <= yrs; t++) pv += 40 / Math.pow(1 + r, t);
      return pv + 1000 / Math.pow(1 + r, yrs);
    };
    const mx = y => 56 + ((y - 1) / 8) * 460;
    const my = p => 30 + ((1300 - p) / 600) * 156;

    let p3d = '', p10d = '';
    for (let y = 1; y <= 9.01; y += 0.25) {
      p3d += (y === 1 ? 'M' : 'L') + `${mx(y).toFixed(1)} ${my(price(y, 3)).toFixed(1)} `;
      p10d += (y === 1 ? 'M' : 'L') + `${mx(y).toFixed(1)} ${my(price(y, 10)).toFixed(1)} `;
    }
    l3.setAttribute('d', p3d);
    l10.setAttribute('d', p10d);
    a10.setAttribute('d', `${p10d} L516 212 L56 212 Z`);

    const bar = v => {
      const filled = Math.max(1, Math.min(12, Math.round(((v - 650) / 650) * 12)));
      return '█'.repeat(filled) + '░'.repeat(12 - filled);
    };

    const update = () => {
      const y = parseFloat(slider.value);
      const p3 = Math.round(price(y, 3));
      const p10 = Math.round(price(y, 10));
      const x = mx(y);
      yieldVal.textContent = `${y.toFixed(1)}%`;
      cur.setAttribute('x1', x); cur.setAttribute('x2', x);
      d3.setAttribute('cx', x); d3.setAttribute('cy', my(p3));
      d10.setAttribute('cx', x); d10.setAttribute('cy', my(p10));
      asciiBox.textContent = ` 3Y  [${bar(p3)}]  ¥${p3}\n10Y  [${bar(p10)}]  ¥${p10}`;
      cap.textContent = Math.abs(y - 4) < 0.05
        ? copy('收益率等于票面利率 4.0%，两只债券均处于平价状态。')
        : y > 4
          ? copy('收益率升至 {yield}%，10 年期跌至 ¥{price}，价格对利率变动更敏感。', { yield: y.toFixed(1), price: p10 })
          : copy('收益率降至 {yield}%，10 年期升至 ¥{price}，溢价幅度高于 3 年期。', { yield: y.toFixed(1), price: p10 });
    };
    slider.addEventListener('input', update, { signal });
    update();
  })();

  /* Knowledge Graph + Node selection */
  (() => {
    const info = {
      time: { title: '时间价值', pct: 91, desc: '连续 3 次独立作答正确，复利与现值直觉扎实，可作为后续估值推导的稳定基础。' },
      cashflow: { title: '现金流', pct: 86, desc: '能够准确拆解各期票息与期末本金现金流，偶尔在半年付息折算上需要提示。' },
      discount: { title: '折现率', pct: 61, desc: '理解基础折现公式，但在市场利率变动与票面利率的区分上曾出现两次混淆。' },
      yield: { title: '收益率', pct: 72, desc: '能够区分名义收益率与到期收益率，建议结合久期加深对利率敏感度的理解。' },
      duration: { title: '久期', pct: 64, desc: '掌握麦考利久期定义，下一步可通过交互曲线直观感受修正久期对价格变动的近似效果。' },
      pricing: { title: '债券定价', pct: 48, desc: '前置节点「时间价值 91%」「现金流 86%」已稳固，但「折现率 → 债券定价」的推导链路仍易出错。建议先巩固此处，再进入风险溢价。' },
      premium: { title: '风险溢价', pct: 35, desc: '受前置节点「债券定价」影响，对信用利差与流动性溢价的定价传导尚不熟练，已排入后续复习队列。' },
    };
    const tEl = root.querySelector('#kg-title');
    const mEl = root.querySelector('#kg-meter');
    const dEl = root.querySelector('#kg-desc');
    root.querySelectorAll('.kg-node').forEach(node => {
      const show = () => {
        const item = info[node.dataset.kg];
        if (!item) return;
        const blocks = Math.round(item.pct / 10);
        tEl.textContent = copy(item.title);
        root.querySelectorAll('.kg-node').forEach(option => option.setAttribute('aria-pressed', String(option === node)));
        mEl.textContent = `[${'█'.repeat(blocks)}${'░'.repeat(10 - blocks)}] ${item.pct}%`;
        dEl.textContent = copy(item.desc);
      };
      node.addEventListener('click', show, { signal });
      node.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          show();
        }
      }, { signal });
    });
  })();

  /* Quiz Feedback */
  (() => {
    const choices = root.querySelectorAll('#quiz-choices .quiz-choice');
    const head = root.querySelector('#quiz-head');
    const text = root.querySelector('#quiz-text');
    const stat = root.querySelector('#quiz-ascii');
    choices.forEach(btn => {
      btn.addEventListener('click', () => {
        choices.forEach(c => c.classList.remove('is-correct', 'is-wrong'));
        const ok = btn.dataset.ans === 'ok';
        btn.classList.add(ok ? 'is-correct' : 'is-wrong');
        if (!ok) root.querySelector('#quiz-choices [data-ans="ok"]').classList.add('is-correct');
        head.textContent = copy(ok ? '回答正确' : '再看一下折现关系');
        head.style.color = ok ? '#8ce0c0' : '#f2a494';
        text.textContent = copy(ok
          ? '债券未来现金流固定时，市场收益率升高意味着每期折现率变大，现值随之下降；期限越长，利率敏感度越高。'
          : '票息已经固定，市场新要求 5% 的回报时，旧债券只能降价卖出，买方才能拿到 5% 的实际收益率。');
        stat.hidden = false;
        stat.textContent = copy(ok
          ? 'Memorix · 4 天后复习'
          : 'Memorix · 明天换一道题再试');
      }, { signal });
    });
  })();
  return () => {
    controller.abort();
    cancelAnimationFrame(initialScroll);
  };
}
