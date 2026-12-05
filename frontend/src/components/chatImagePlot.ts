type Point = [number, number];
const CURVE_STEPS = 64;

function numbers(value: string) {
  return value.trim().split(/\s+/).map(part => {
    const fraction = part.match(/^([+-]?\d+)\/([1-9]\d*)$/);
    return fraction ? Number(fraction[1]) / Number(fraction[2]) : Number(part);
  });
}

function quadraticPoints(value: string): Point[] {
  const values = numbers(value);
  if (values.length !== 5 || !values.every(Number.isFinite)) return [];
  const [a, b, c, start, end] = values;
  if (end <= start) return [];
  return Array.from({ length: CURVE_STEPS + 1 }, (_, index) => {
    const x = index === CURVE_STEPS ? end : start + (end - start) * index / CURVE_STEPS;
    return [x, (a * x + b) * x + c];
  });
}

function linePoints(line: string, domain: number[]): Point[] {
  const coefficients = line.trim().split(/\s+/).map(Number);
  if (coefficients.length !== 3 || !coefficients.every(Number.isFinite)) return [];
  const [a, b, c] = coefficients;
  const [xMin, xMax, yMin, yMax] = domain;
  const edges: Point[] = [
    ...(b ? [[xMin, (c - a * xMin) / b], [xMax, (c - a * xMax) / b]] as Point[] : []),
    ...(a ? [[(c - b * yMin) / a, yMin], [(c - b * yMax) / a, yMax]] as Point[] : []),
  ];
  return edges.filter(([x, y], index) => xMin <= x && x <= xMax && yMin <= y && y <= yMax &&
    edges.findIndex(([otherX, otherY]) => x === otherX && y === otherY) === index).slice(0, 2);
}

function segmentIntersection([ax, ay]: Point, [bx, by]: Point, [cx, cy]: Point, [dx, dy]: Point): Point | undefined {
  const rx = bx - ax, ry = by - ay, sx = dx - cx, sy = dy - cy;
  const determinant = rx * sy - ry * sx;
  if (!determinant) return;
  const i = ((cx - ax) * sy - (cy - ay) * sx) / determinant;
  const j = ((cx - ax) * ry - (cy - ay) * rx) / determinant;
  if (i >= 0 && i <= 1 && j >= 0 && j <= 1) return [ax + i * rx, ay + i * ry];
}

function intersection(first: Point[], second: Point[]): Point | undefined {
  let found: Point | undefined;
  for (let i = 1; i < first.length; i++) {
    for (let j = 1; j < second.length; j++) {
      const point = segmentIntersection(first[i - 1], first[i], second[j - 1], second[j]);
      if (!point) continue;
      if (found && Math.hypot(point[0] - found[0], point[1] - found[1]) > 1e-8) return;
      found = point;
    }
  }
  return found;
}

export function renderChatImagePlot(chart: HTMLElement) {
  const domain = numbers(chart.dataset.domain || '');
  if (domain.length !== 4 || !domain.every(Number.isFinite)) return false;
  const [xMin, xMax, yMin, yMax] = domain;
  const xRange = xMax - xMin, yRange = yMax - yMin;
  if (xRange <= 0 || yRange <= 0 || !Number.isFinite(xRange + yRange)) return false;
  const equalScale = chart.hasAttribute('data-equal-scale');
  const withinPlot = ([x, y]: number[]) => Number.isFinite(x) && Number.isFinite(y) &&
    xMin <= x && x <= xMax && yMin - 1e-9 <= y && y <= yMax + 1e-9;

  const series = Array.from(chart.querySelectorAll<HTMLElement>('[data-series]'), node => ({
    label: node.dataset.series || '',
    quadratic: node.hasAttribute('data-quadratic'),
    limit: node.dataset.quadratic ? CURVE_STEPS + 1 : 20,
    points: node.dataset.quadratic ? quadraticPoints(node.dataset.quadratic) :
      node.dataset.line ? linePoints(node.dataset.line, domain) :
      (node.dataset.points || '').trim().split(/\s+/).map(pair => pair.split(',').map(Number)),
  }));
  if (!series.length || series.length > 2 || series.some(({ points, limit, quadratic }) => points.length < 2 ||
      points.length > limit || points.some(point => point.length !== 2 ||
        (quadratic ? !point.every(Number.isFinite) : !withinPlot(point))))) return false;

  const markers = Array.from(chart.querySelectorAll<HTMLElement>('[data-point]'), entry => ({
    position: numbers(entry.dataset.point || ''), label: entry.textContent?.trim().slice(0, 32), id: entry.id,
  }));
  const vectorScale = Number(chart.dataset.vectorScale ?? 1);
  const vectors = Array.from(chart.querySelectorAll<HTMLElement>('[data-vector]'), entry => numbers(entry.dataset.vector || ''));
  if (markers.length > 12 || markers.some(({ position }) => position.length !== 2 || !withinPlot(position)) ||
      vectors.length > 12 || (vectors.length > 0 && (!equalScale || !Number.isFinite(vectorScale) || vectorScale <= 0)) ||
      vectors.some(vector => {
        const [x, y, vx, vy] = vector;
        return vector.length !== 4 || !withinPlot([x, y]) || !(Math.hypot(vx, vy) > 0) ||
          !withinPlot([x + vectorScale * vx, y + vectorScale * vy]);
      })) return false;

  const node = (className: string, text = '') => {
    const element = chart.ownerDocument.createElement('div');
    element.className = className;
    element.textContent = text;
    return element;
  };
  const xPosition = (x: number) => (x - xMin) / xRange * 100;
  const yPosition = (y: number) => (yMax - y) / yRange * 100;
  const number = (value: number) => String(Number(value.toPrecision(6)));
  const legend = node('legend');
  const plot = node('plot-area');
  if (equalScale) {
    plot.classList.add('equal-scale');
    const ratio = xRange / yRange;
    plot.style.aspectRatio = String(ratio);
    chart.style.boxSizing = 'content-box';
    chart.style.maxWidth = `${720 * ratio}px`;
    chart.style.marginInline = 'auto';
  }
  for (const tick of [0, 25, 50, 75, 100]) {
    const xTick = node('x-tick', number(xMin + xRange * (tick / 100)));
    const yTick = node('y-tick', number(yMax - yRange * (tick / 100)));
    xTick.style.left = `${tick}%`;
    yTick.style.top = `${tick}%`;
    plot.append(xTick, yTick);
  }
  series.forEach(({ label, points }, index) => {
    const colorClass = index ? ' warm' : '';
    if (label) legend.append(node(`legend-item${colorClass}`, label));
    points.slice(1).forEach(([x, y], pointIndex) => {
      const [startX, startY] = points[pointIndex];
      const ax = xPosition(startX), ay = yPosition(startY), bx = xPosition(x), by = yPosition(y);
      const length = Math.hypot(bx - ax, by - ay);
      if (!length) return;
      const dx = (by - ay) / length * .44, dy = (ax - bx) / length * .44;
      const line = node(`series${colorClass}`);
      line.style.clipPath = `polygon(${ax + dx}% ${ay + dy}%, ${bx + dx}% ${by + dy}%, ${bx - dx}% ${by - dy}%, ${ax - dx}% ${ay - dy}%)`;
      plot.append(line);
    });
  });
  for (const [x, y, vx, vy] of vectors) {
    const endX = x + vectorScale * vx, endY = y + vectorScale * vy;
    const length = Math.hypot(endX - x, endY - y);
    if (!length) continue;
    const ux = (endX - x) / length, uy = (endY - y) / length;
    const head = Math.min(xRange * .022, length * .33);
    const neckX = endX - head * ux, neckY = endY - head * uy;
    const corner = (px: number, py: number, offset: number) =>
      `${xPosition(px - offset * uy)}% ${yPosition(py + offset * ux)}%`;
    const bodyHalf = head * .14, headHalf = head * .48;
    const polygon = [corner(x, y, bodyHalf), corner(neckX, neckY, bodyHalf), corner(neckX, neckY, headHalf),
      corner(endX, endY, 0), corner(neckX, neckY, -headHalf), corner(neckX, neckY, -bodyHalf), corner(x, y, -bodyHalf)];
    const arrow = node('series warm plot-vector');
    arrow.style.clipPath = `polygon(${polygon.join(', ')})`;
    plot.append(arrow);
  }
  if (vectors.length && chart.dataset.vectorLabel) {
    legend.append(node('legend-item warm', chart.dataset.vectorLabel.slice(0, 40)));
  }
  for (const { position: [x, y], label, id } of markers) {
    const marker = node('marker plot-point');
    if (id) marker.id = id;
    marker.style.left = `${xPosition(x)}%`;
    marker.style.top = `${yPosition(y)}%`;
    if (label) marker.append(node('plot-point-label', label));
    plot.append(marker);
  }
  if (chart.dataset.intersection && series.length === 2) {
    const point = intersection(series[0].points as Point[], series[1].points as Point[]);
    if (point && withinPlot(point)) {
      const [x, y] = point;
      const left = xPosition(x), top = yPosition(y);
      const guide = node('plot-guide');
      guide.style.width = `${left}%`;
      guide.style.top = `${top}%`;
      const marker = node('marker');
      marker.style.left = `${left}%`;
      marker.style.top = `${top}%`;
      const name = chart.dataset.intersection.split(/[（(]/, 1)[0].trim();
      const label = node(`annotation${left >= 50 ? ' before-marker' : ''}`,
        `${name} (${number(x)}, ${number(y)})`.trim());
      marker.append(label);
      plot.append(guide, marker);
    }
  }
  chart.className = 'plot';
  chart.replaceChildren(legend, node('axis-y', chart.dataset.yLabel), plot, node('axis-x', chart.dataset.xLabel));
  return true;
}
