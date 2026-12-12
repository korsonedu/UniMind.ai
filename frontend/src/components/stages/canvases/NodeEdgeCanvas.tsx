import { useLayoutEffect, useMemo, useRef } from 'react';
import type { CanvasEdge, CanvasItem, CanvasPointer } from '../types';
import './NodeEdgeCanvas.css';

const fontSize = 14;
const lineHeight = 18;
const gap = 8;
const segmenter = new Intl.Segmenter('zh', { granularity: 'grapheme' });

function nodeLabel(label: string) {
  const letters = Array.from(segmenter.segment(label), item => item.segment);
  // Balance the text rectangle, then fit its diagonal inside the circle.
  const rows = letters.length <= 3 ? 1 : Math.round(Math.sqrt(letters.length * fontSize / lineHeight));
  const lines = Array.from({ length: rows }, (_, i) => letters.slice(
    Math.ceil(i * letters.length / rows), Math.ceil((i + 1) * letters.length / rows),
  ).join(''));
  // A composite glyph can occupy several cells on devices without a matching ligature.
  const columns = Math.max(...lines.map(line => Array.from(line).length));
  const diameter = Math.hypot(columns * fontSize, rows * lineHeight);
  return { lines, radius: Math.max(23, Math.ceil(diameter / 2) + 4) };
}

function layoutGraph(nodes: readonly CanvasItem[], edges: readonly CanvasEdge[], pointers: readonly CanvasPointer[] = []) {
  const children = new Map(nodes.map(node => [node.id, [] as string[]]));
  const incoming = new Set<string>();
  for (const edge of edges) {
    if (!children.has(edge.target_id)) continue;
    const sources = children.get(edge.source_id);
    if (sources) {
      sources.push(edge.target_id);
      incoming.add(edge.target_id);
    }
  }

  // A breadth-first forest places shared children once and keeps cyclic edges drawable.
  const layoutChildren = new Map<string, string[]>();
  const depths = new Map<string, number>();
  const roots: string[] = [];
  for (const node of [...nodes.filter(node => !incoming.has(node.id)), ...nodes]) {
    if (depths.has(node.id)) continue;
    roots.push(node.id);
    depths.set(node.id, 0);
    const queue = [node.id];
    for (const id of queue) {
      const newChildren = [];
      for (const child of children.get(id) ?? []) {
        if (depths.has(child)) continue;
        newChildren.push(child);
        queue.push(child);
        depths.set(child, depths.get(id)! + 1);
      }
      layoutChildren.set(id, newChildren);
    }
  }

  const labels = new Map(nodes.map(node => [node.id, nodeLabel(node.label)]));
  const captions = new Map<string, string>();
  for (const { item_id, label } of pointers) {
    const previous = captions.get(item_id);
    captions.set(item_id, previous ? `${previous} · ${label}` : `↓ ${label}`);
  }
  const rows: { radius: number; caption: number; y: number }[] = [];
  const spans = new Map<string, number>();
  const totalWidth = (ids: string[]) => ids.reduce((total, id) => total + spans.get(id)!, 0);
  for (const id of [...layoutChildren.keys()].reverse()) {
    const { radius } = labels.get(id)!;
    const caption = captions.get(id);
    const row = rows[depths.get(id)!] ??= { radius: 0, caption: 0, y: 0 };
    row.radius = Math.max(row.radius, radius);
    if (caption) row.caption = lineHeight + 4;
    const ownWidth = Math.max(2 * radius, (caption?.length ?? 0) * fontSize);
    spans.set(id, Math.max(ownWidth + gap, totalWidth(layoutChildren.get(id)!)));
  }
  const width = totalWidth(roots);
  let height = 0;
  for (const row of rows) {
    row.y = height + row.caption + row.radius + 12;
    height = row.y + row.radius + 12;
  }
  const points = new Map<string, { x: number; y: number }>();

  function place(id: string, left: number) {
    const x = left + spans.get(id)! / 2;
    points.set(id, { x, y: rows[depths.get(id)!].y });
    const children = layoutChildren.get(id)!;
    let offset = x - totalWidth(children) / 2;
    for (const child of children) {
      place(child, offset);
      offset += spans.get(child)!;
    }
  }

  let offset = 0;
  for (const root of roots) {
    place(root, offset);
    offset += spans.get(root)!;
  }
  return { points, width, height, labels, captions };
}

export function NodeEdgeCanvas({
  nodes, edges = [], highlights = [], warningIds = [], activeIds, lockedIds = [], onToggle, pointers, ariaLabel = '连线图',
}: {
  nodes: readonly CanvasItem[];
  edges?: readonly CanvasEdge[];
  highlights?: readonly string[];
  warningIds?: readonly string[];
  activeIds?: readonly string[];
  lockedIds?: readonly string[];
  onToggle?: (id: string) => void;
  pointers?: readonly CanvasPointer[];
  ariaLabel?: string;
}) {
  const { points, width, height, labels, captions } = useMemo(
    () => layoutGraph(nodes, edges, pointers), [nodes, edges, pointers],
  );
  const viewport = useRef<HTMLDivElement>(null);
  const selectedId = highlights.find(id => points.has(id));
  useLayoutEffect(() => {
    const box = viewport.current;
    if (!box || !selectedId || box.clientWidth >= width) return;
    const { x } = points.get(selectedId)!;
    const { radius } = labels.get(selectedId)!;
    if (x - radius < box.scrollLeft || x + radius > box.scrollLeft + box.clientWidth) {
      box.scrollLeft = x - box.clientWidth / 2;
    }
  }, [selectedId, points, labels, width]);
  const occupied = new Map(nodes.map(node => [node.id, activeIds ? activeIds.includes(node.id) : node.occupied !== false]));
  const graph = <svg className="stage-node-edge" width={width} height={height}
    role={onToggle ? 'group' : 'img'} aria-label={ariaLabel}>
    {edges.map(edge => {
      const source = points.get(edge.source_id);
      const target = points.get(edge.target_id);
      if (!source || !target) return null;
      const on = occupied.get(edge.source_id) && occupied.get(edge.target_id);
      const state = warningIds.includes(edge.id) ? 'warning'
        : highlights.includes(edge.id) || (activeIds && on) ? 'focus' : undefined;
      return <line key={edge.id} className="stage-node-edge-line" data-state={state} data-occupied={on}
        x1={source.x} y1={source.y} x2={target.x} y2={target.y} />;
    })}
    {nodes.map(node => {
      const point = points.get(node.id)!;
      const on = occupied.get(node.id) === true;
      const selected = highlights.includes(node.id) || (activeIds !== undefined && on);
      const state = warningIds.includes(node.id) ? 'warning' : node.tone ?? (selected ? 'focus' : undefined);
      const locked = lockedIds.includes(node.id);
      const pointerLabel = captions.get(node.id);
      const { lines, radius } = labels.get(node.id)!;
      return <g key={node.id} className="stage-graph-node" transform={`translate(${point.x} ${point.y})`}
        data-state={state} data-occupied={on} data-selected={selected}
        role={onToggle ? 'button' : undefined} tabIndex={onToggle && !locked ? 0 : undefined}
        aria-label={onToggle ? node.label : undefined} aria-pressed={onToggle ? (activeIds ? on : selected) : undefined}
        aria-disabled={onToggle && locked ? true : undefined}
        onClick={onToggle && !locked ? () => onToggle(node.id) : undefined}
        onKeyDown={onToggle && !locked ? event => {
          if (event.key !== 'Enter' && event.key !== ' ') return;
          event.preventDefault();
          if (!event.repeat) onToggle(node.id);
        } : undefined}>
        <title>{node.label}</title>
        <circle r={radius} />
        <text textAnchor="middle" dominantBaseline="central" fontSize={fontSize}>
          {lines.map((line, i) => <tspan key={i} x={0} y={(i - (lines.length - 1) / 2) * lineHeight}>{line}</tspan>)}
        </text>
        {pointerLabel && <text className="stage-graph-pointer" textAnchor="middle" y={-radius - 8}>{pointerLabel}</text>}
      </g>;
    })}
  </svg>;
  return <div className="stage-graph-scroll" ref={viewport}>{graph}</div>;
}
