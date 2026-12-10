'use strict';

/*
 * Abstract Point-Cloud Hero: Layered Dune Horizon + Tilted Cosmic Orbital Ring
 * Distinct silhouette from the homepage's diagonal fold — combining undulating
 * horizontal dune crests with a vast tilted elliptical star-dust ring above.
 */
(() => {
  const original = document.querySelector('#star-field');
  if (!original) return;

  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const glow = (distance, spread) => Math.exp(-(distance * distance) / (2 * spread * spread));
  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

  function createWebGLRenderer(el) {
    const canvas = el.cloneNode();
    const gl = canvas.getContext('webgl', { depth: false, antialias: false, alpha: true });
    if (!gl) return null;

    const program = gl.createProgram();
    const stages = [
      [gl.VERTEX_SHADER, `
        attribute vec4 grain;
        attribute vec3 style;
        uniform vec3 viewport;
        uniform vec4 lens;
        uniform float time;
        varying float alpha;
        varying float warmth;
        void main() {
          float t = time * .22;
          bool narrow = viewport.x < 640.;
          vec2 pos = grain.xy;
          if (narrow) pos = vec2((pos.x - .18) * 1.18, pos.y * .86 + .08);

          // style.z: 0.0 = dune horizon wave, 1.0 = orbital cosmic ring, 0.5 = deep stars
          if (style.z > .75) {
            // Gentle orbital drift along tilted ring
            float angle = grain.w + t * .14;
            float rx = .26 + (grain.x - .74) * .55;
            float ry = .095 + (grain.y - .34) * .45;
            float tilt = -.36;
            vec2 ring = vec2(cos(angle) * rx, sin(angle) * ry);
            vec2 rot = vec2(ring.x * cos(tilt) - ring.y * sin(tilt), ring.x * sin(tilt) + ring.y * cos(tilt));
            pos = vec2(.75, .36) + rot;
            if (narrow) pos = vec2(.58, .28) + rot * .85;
          } else if (style.z < .25) {
            // Rolling desert wind-drift across dune ridges
            pos.x += .0045 * sin(grain.w + t * 1.1) + .0025 * cos(grain.y * 14. - t * .7);
            pos.y += .0040 * sin(grain.x * 8.5 - t * .9 + grain.w * .4);
          } else {
            // Subtle starlight breathing
            pos.y += .0012 * sin(grain.w + t * .6);
          }

          pos *= viewport.xy;

          vec2 delta = pos - lens.xy;
          float dist = length(delta);
          if (lens.w > .015 && dist < lens.z) {
            float falloff = 1. - dist / lens.z;
            float press = falloff * falloff * lens.w;
            pos += (delta * (40. / max(14., dist)) + vec2(3., -6.)) * press;
          }

          float size = grain.z * viewport.z * (narrow ? .86 : 1.);
          gl_PointSize = max(1., size + .66);
          float twinkle = style.z > .3 && style.z < .7 ? (.72 + .28 * sin(grain.w * 3. + t * 2.2)) : 1.;
          alpha = style.x * twinkle * min(1., size * size * 1.45);
          warmth = style.y;
          gl_Position = vec4(pos.x / viewport.x * 2. - 1., 1. - pos.y / viewport.y * 2., 0., 1.);
        }
      `],
      [gl.FRAGMENT_SHADER, `
        precision mediump float;
        varying float alpha;
        varying float warmth;
        void main() {
          float edge = length(gl_PointCoord - .5) * 2.;
          vec3 starTone = vec3(.820, .855, .915);
          vec3 duneTone = vec3(.886, .804, .678);
          vec3 col = mix(starTone, duneTone, warmth);
          gl_FragColor = vec4(col, alpha * (1. - smoothstep(.16, 1., edge)));
        }
      `],
    ];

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

    const uViewport = gl.getUniformLocation(program, 'viewport');
    const uLens = gl.getUniformLocation(program, 'lens');
    const uTime = gl.getUniformLocation(program, 'time');
    const buffer = gl.createBuffer();
    el.replaceWith(canvas);

    let totalCount = 0;
    return {
      canvas,
      load(items) {
        totalCount = items.length;
        const data = new Float32Array(totalCount * 7);
        for (let i = 0; i < totalCount; i++) {
          const g = items[i];
          const off = i * 7;
          data[off] = g.x;
          data[off + 1] = g.y;
          data[off + 2] = g.size;
          data[off + 3] = g.phase;
          data[off + 4] = g.opacity;
          data[off + 5] = g.warmth;
          data[off + 6] = g.kind;
        }
        gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
        gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
        const aGrain = gl.getAttribLocation(program, 'grain');
        const aStyle = gl.getAttribLocation(program, 'style');
        gl.enableVertexAttribArray(aGrain);
        gl.vertexAttribPointer(aGrain, 4, gl.FLOAT, false, 28, 0);
        gl.enableVertexAttribArray(aStyle);
        gl.vertexAttribPointer(aStyle, 3, gl.FLOAT, false, 28, 16);
      },
      resize() { gl.viewport(0, 0, canvas.width, canvas.height); },
      draw(w, h, t, px, py, radius, strength) {
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.uniform3f(uViewport, w, h, canvas.width / w);
        gl.uniform4f(uLens, px, py, radius, strength);
        gl.uniform1f(uTime, t);
        gl.drawArrays(gl.POINTS, 0, totalCount);
      },
    };
  }

  const renderer = createWebGLRenderer(original);
  const canvas = renderer ? renderer.canvas : original;
  const ctx = renderer ? null : canvas.getContext('2d');
  if (!renderer && !ctx) return;

  let seed = 20261210;
  const random = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };

  const points = [];

  /* 1. Layered Horizontal Dune Ridges (lower horizon, 21,000 grains) */
  for (let i = 0; i < 21000; i++) {
    const u = random();
    const layer = i < 9500 ? 0 : i < 16500 ? 1 : 2;
    const normal = Math.sqrt(-2 * Math.log(Math.max(0.0001, random()))) * Math.cos(random() * Math.PI * 2);
    const detail = random();
    const grain = random();

    const x = 0.08 + u * 0.98;
    const ridge0 = 0.72 - 0.095 * Math.sin(u * 4.2 - 0.4) - 0.045 * Math.cos(u * 8.6 + 0.7);
    const ridge1 = 0.81 - 0.075 * Math.sin(u * 5.1 + 1.1) + 0.032 * Math.sin(u * 10.5);
    const ridge2 = 0.90 - 0.055 * Math.sin(u * 3.8 + 2.3);
    const baseY = layer === 0 ? ridge0 : layer === 1 ? ridge1 : ridge2;

    const isCrest = detail < 0.28;
    const spread = isCrest ? 0.009 : (0.042 + layer * 0.015);
    const y = baseY + Math.abs(normal) * spread * (isCrest ? 0.55 : 1.15) - (isCrest ? 0.003 : 0);

    const rightFade = clamp((x - 0.14) * 1.45, 0, 1);
    const crestGlow = glow(u - (layer === 0 ? 0.68 : layer === 1 ? 0.56 : 0.78), 0.26);
    let opacity = (0.12 + 0.66 * crestGlow) * rightFade * (isCrest ? 1.15 : 0.52);
    opacity *= (0.35 + 0.65 * grain) * (layer === 0 ? 0.95 : layer === 1 ? 0.72 : 0.52);

    points.push({
      x,
      y,
      size: 0.46 + detail * (isCrest ? 0.92 : 0.74),
      phase: u * 11 + layer * 2.1,
      opacity: clamp(opacity, 0.02, 0.84),
      warmth: clamp(0.62 + crestGlow * 0.36, 0.5, 1.0),
      kind: 0.0,
    });
  }

  /* 2. Tilted Elliptical Cosmic Orbital Ring (upper-right sky, 12,500 grains) */
  for (let i = 0; i < 12500; i++) {
    const angle = random() * Math.PI * 2;
    const normal = Math.sqrt(-2 * Math.log(Math.max(0.0001, random()))) * Math.cos(random() * Math.PI * 2);
    const detail = random();
    const grain = random();

    // Concentrate into twin concentric dusty ring bands
    const band = i % 3 === 0 ? 0.08 : 0.0;
    const radialOffset = band + normal * (detail < 0.3 ? 0.022 : 0.075);
    const sunlit = Math.max(0.18, 0.52 + 0.48 * Math.cos(angle + 0.75));
    const opacity = (0.08 + 0.54 * sunlit * glow(normal, 1.05)) * (0.3 + 0.7 * grain);

    points.push({
      x: 0.74 + radialOffset,
      y: 0.34 + radialOffset * 0.72,
      size: 0.42 + detail * 0.85,
      phase: angle,
      opacity: clamp(opacity, 0.02, 0.76),
      warmth: clamp(0.18 + sunlit * 0.48, 0.1, 0.72),
      kind: 1.0,
    });
  }

  /* 3. Deep Cosmic Starfield (upper sky, 3,800 grains) */
  for (let i = 0; i < 3800; i++) {
    const u = random();
    const v = random();
    const detail = random();
    const lum = random() * random();
    points.push({
      x: u,
      y: v * 0.72,
      size: 0.42 + lum * 1.05,
      phase: random() * Math.PI * 2,
      opacity: clamp((0.05 + lum * 0.46) * (0.25 + 0.75 * u), 0.02, 0.72),
      warmth: detail > 0.78 ? 0.65 : 0.06,
      kind: 0.5,
    });
  }

  if (renderer) renderer.load(points);

  let width = 0, height = 0, visible = true, time = 0;
  let targetX = -1000, targetY = -1000, pointerX = 0, pointerY = 0;
  let targetStrength = 0, strength = 0, moveTime = -Infinity;
  const area = canvas.parentElement;

  function draw(frames = 1) {
    if (!width || !height) return;
    const narrow = width < 640;
    const radius = narrow ? 72 : 135;
    const follow = 1 - 0.90 ** frames;
    strength += (targetStrength - strength) * (1 - 0.915 ** frames);
    pointerX += (targetX - pointerX) * follow;
    pointerY += (targetY - pointerY) * follow;

    if (renderer) {
      renderer.draw(width, height, time, pointerX, pointerY, radius, strength);
      return;
    }

    ctx.clearRect(0, 0, width, height);
    const tilt = -0.36;
    for (let i = 0; i < points.length; i += 2) {
      const g = points[i];
      let px = g.x;
      let py = g.y;
      if (g.kind > 0.75) {
        const ang = g.phase + time * 0.03;
        const rx = 0.26 + (g.x - 0.74) * 0.55;
        const ry = 0.095 + (g.y - 0.34) * 0.45;
        const cx = Math.cos(ang) * rx;
        const cy = Math.sin(ang) * ry;
        px = 0.75 + cx * Math.cos(tilt) - cy * Math.sin(tilt);
        py = 0.36 + cx * Math.sin(tilt) + cy * Math.cos(tilt);
      }
      ctx.fillStyle = g.warmth > 0.45
        ? `rgba(226,205,173,${g.opacity.toFixed(3)})`
        : `rgba(209,218,233,${g.opacity.toFixed(3)})`;
      ctx.fillRect(px * width, py * height, g.size, g.size);
    }
  }

  new ResizeObserver(() => {
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    if (!width || !height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 1.65);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    if (renderer) renderer.resize();
    else ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    draw();
  }).observe(canvas);

  if (area) {
    area.addEventListener('pointermove', (e) => {
      if (e.pointerType !== 'mouse' || reducedMotion.matches) return;
      const box = canvas.getBoundingClientRect();
      targetX = e.clientX - box.left;
      targetY = e.clientY - box.top;
      if (strength < 0.025) {
        pointerX = targetX;
        pointerY = targetY;
      }
      targetStrength = 1;
      moveTime = performance.now();
    }, { passive: true });
    area.addEventListener('pointerleave', () => { targetStrength = 0; });
  }

  let frame = 0, previous = 0;
  function tick(now) {
    frame = 0;
    const elapsed = previous ? Math.min(55, now - previous) : 0;
    time += elapsed / 1000;
    previous = now;
    if (now - moveTime > 580) targetStrength = 0;
    draw(renderer ? Math.max(1, elapsed * 0.03) : 1);
    sync();
  }

  function sync() {
    if (visible && !document.hidden && !reducedMotion.matches) {
      if (!frame) frame = requestAnimationFrame(tick);
    } else {
      cancelAnimationFrame(frame);
      frame = 0;
    }
  }

  if (area) {
    new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      sync();
    }).observe(area);
  }
  document.addEventListener('visibilitychange', sync);
  reducedMotion.addEventListener('change', sync);
  sync();
})();
