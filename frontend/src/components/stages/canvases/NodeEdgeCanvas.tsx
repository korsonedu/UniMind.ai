import { useMemo } from 'react';
import type { CanvasEdge, CanvasItem, CanvasPointer } from '../types';
import './NodeEdgeCanvas.css';

type Point = { x: number; y: number };

function layoutGraph(nodes: readonly CanvasItem[], edges: readonly CanvasEdge[]) {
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

  const spans = new Map<string, number>();
  for (const id of [...layoutChildren.keys()].reverse()) {
    const span = layoutChildren.get(id)!.reduce((total, child) => total + spans.get(child)!, 0);
    spans.set(id, Math.max(1, span));
  }
  const leafCount = roots.reduce((total, id) => total + spans.get(id)!, 0);
  const width = Math.max(280, leafCount * 74 + 32);
  const height = Math.max(126, 82 + Math.max(0, ...depths.values()) * 62);
  const points = new Map<string, Point>();

  function place(id: string, left: number) {
    const span = spans.get(id)!;
    points.set(id, { x: 16 + (left + span / 2) * (width - 32) / leafCount, y: 40 + depths.get(id)! * 62 });
    let offset = left;
    for (const child of layoutChildren.get(id)!) {
      place(child, offset);
      offset += spans.get(child)!;
    }
  }

  let offset = 0;
  for (const root of roots) {
    place(root, offset);
    offset += spans.get(root)!;
  }
  return { points, width, height };
}

export function NodeEdgeCanvas({
  nodes, edges = [], highlights = [], warningIds = [], activeIds, lockedIds = [], onToggle, pointers = [], ariaLabel = '连线图',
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
  const { points, width, height } = useMemo(() => layoutGraph(nodes, edges), [nodes, edges]);
  const occupied = new Map(nodes.map(node => [node.id, activeIds ? activeIds.includes(node.id) : node.occupied !== false]));
  return <svg className="stage-node-edge" viewBox={`0 0 ${width} ${height}`}
    style={{ maxHeight: Math.max(220, height) }} role={onToggle ? 'group' : 'img'} aria-label={ariaLabel}>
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
      const pointerLabel = pointers.filter(pointer => pointer.item_id === node.id).map(pointer => pointer.label).join(' · ');
      const visibleLabel = node.label.length > 7 ? `${node.label.slice(0, 6)}…` : node.label;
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
        <circle r="19" />
        <text textAnchor="middle" dy="0.34em" fontSize={visibleLabel.length > 4 ? 9 : 12}>{visibleLabel}</text>
        {pointerLabel && <text className="stage-graph-pointer" textAnchor="middle" y="-26">↓ {pointerLabel}</text>}
      </g>;
    })}
  </svg>;
}
