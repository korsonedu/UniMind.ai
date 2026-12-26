import { GraphNotePicker, PassageTools } from './GraphBlockLinks';
import { startGraphDrag, useGraphLinks, type GraphAttachment, type GraphExcerpt, type GraphQuestion, type RenderRelated } from './useGraphLinks';
import { ContextMenu, ContextMenuContent, ContextMenuItem, ContextMenuSub, ContextMenuSubContent, ContextMenuSubTrigger, ContextMenuTrigger } from './ui/context-menu';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger } from './ui/dropdown-menu';
import { Progress } from './ui/progress';
import { Button } from './ui/button';
import { SearchClear } from '@/components/ui/search-clear';
import { clearSearchOnEscape } from '@/components/ui/search-clear-keyboard';
import { isInterestLearning } from '@/lib/learningPolicy';
import { t, useLocale } from '@/i18n';
import {
  ArrowCounterClockwise, ArrowRight, ArrowsInSimple, ArrowsOutSimple, Bank, BookOpen, CaretDown, CaretLeft, CaretRight, ChartLineUp, ChatCircleDots, Check,
  Compass, Database, FileText, Graph, LockSimple, MagnifyingGlass, MapTrifold, Minus, NotePencil, Palette, Plus, PushPin, Selection, SquaresFour, Stack, X,
} from '@phosphor-icons/react';
import { useCallback, useEffect, useEffectEvent, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, MouseEvent as ReactMouseEvent, PointerEvent as ReactPointerEvent, ReactNode, RefObject } from 'react';
import type { BaselineSummary, BlockRetentionMap, KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import type { SourceAnchor } from '@/types/workbench';
import type { ProjectBlockStageProgress } from '@/lib/projectLearning';
import { inferAtomDifficultyTier, KNOWLEDGE_MICRO_LESSONS_ENABLED, resolvePublicAssetLink } from '@/lib/knowledgeBuilderApi';
import {
  adaptKnowledgeTree, computeCanvasGeometry, computeColumnLayout, computeOuterWireRoutes,
  deriveBlockStates, edgeOffset, foldChapters, graphChapters, placeBlockPreview, roundedOrthoPath, toGutter,
  type AdaptedBlock, type AdaptedEdge, type AdaptedStep, type BlockLearningState, type BoxRect, type ComputedOuterWire,
} from '@/lib/knowledgeBuilderLayout';

export type KnowledgeGraphViewport = { left: number; top: number; zoom: number; centeredChapterId?: number; openChapterIds?: ReadonlySet<number> };
export type KnowledgeGraphReturn = { blockId: number; nextBlockId?: number; locate?: boolean };

type RelatedChat = { title: ReactNode; text: ReactNode; open: () => void };
export interface GraphNavigation {
  onSelectBlock?: (id?: number) => void;
  graphSource?: { id: string; title: string; blockId?: number; locate: (anchor: SourceAnchor) => void };
  relatedChats?: (blockId: number, pins: GraphExcerpt[]) => RelatedChat[];
}

interface KnowledgeBuilderGraphProps extends GraphNavigation {
  guided?: boolean;
  blockProgress?: Record<number, string>;
  stageProgress?: Readonly<Record<number, ProjectBlockStageProgress>>;
  stageTitleByBlock?: ReadonlyMap<number, string>;
  openedBlockIds?: ReadonlySet<number>;
  renderRelated?: RenderRelated;
  hasRelated?: (id: number) => boolean;
  sidePanelOpen?: boolean;
  tree: KnowledgeTreeBuildDetail;
  centerInViewport?: boolean;
  canvasControls?: boolean;
  viewportKey?: string;
  returnFocus?: KnowledgeGraphReturn;
  cardMode?: 'study' | 'scope';
  headerLeftSlot?: ReactNode;
  headerRightSlot?: ReactNode;
  canvasStatus?: ReactNode;
  onPrioritizeBlock?: (id: number) => void;
  pendingPriorityBlockIds?: ReadonlySet<number>;
  canvasTopSlot?: ReactNode;
  renderFeedback?: (viewport: { w: number; h: number }, anchor?: BoxRect) => ReactNode;
  blockRetention?: BlockRetentionMap;
  assessmentDueBlockIds?: ReadonlySet<number>;
  rechargedBlockIds?: ReadonlySet<number>;
  onRechargeBlock?: (blockId: number) => void;
  selectedBlockIds?: ReadonlySet<number>;
  pathBlockIds?: ReadonlySet<number>;
  onToggleBlockSelection?: (id: number) => void;
  onStudyBlock?: (blockId: number, atomId?: number | null) => void;
  onAskBlocks?: (prompt: string) => void;
  onOpenBlockChat?: (blockId: number, block: AdaptedBlock) => void;
  onAdjustBlock?: (block: AdaptedBlock) => void;
  feedbackBlockId?: number;
  onLocateBlock?: (blockId: number) => void;
  studyLabel?: string;
}

interface TooltipState {
  title: string;
  body: string;
  x: number;
  y: number;
  above: boolean;
}

interface ComputedInnerWire {
  key: string;
  d: string;
  kind: 'progression' | 'contrast';
  fromName: string;
  toName: string;
  reason: string;
}

interface InnerWireResult {
  width: number;
  height: number;
  wires: ComputedInnerWire[];
}

const SUMMARY_HEIGHT = 44;

function noteBranch(box: BoxRect, x: number, y: number, summaryHeight: number, shifted = false) {
  const cx = box.x + box.w / 2, cy = box.y + box.h / 2;
  const dx = x - cx, dy = y - cy;
  const gapX = Math.abs(dx) - box.w / 2, gapY = Math.abs(dy) - box.h / 2;
  if (gapX <= 0 && gapY <= 0) return;
  function curve(px: number, py: number, path: string) {
    return { px, py, d: `M${px} ${py} ${path}` };
  }
  const side = dx < 0 ? -1 : 1;
  const sideX = cx + side * box.w / 2;
  const sideY = cy + edgeOffset(box.h, dy, Math.abs(dx));
  if (gapX > gapY && !(shifted && y < box.y)) {
    const mid = (sideX + x) / 2;
    return curve(sideX, sideY, `C${mid} ${sideY} ${mid} ${y} ${x} ${y}`);
  }
  const edge = dy < 0 ? box.y : box.y + box.h;
  if (dy > 0 && summaryHeight && gapY > summaryHeight) {
    const outer = sideX + side * box.h * .2;
    const clear = edge + summaryHeight;
    const mid = (clear + y) / 2;
    return curve(sideX, sideY, `Q${outer} ${sideY} ${outer} ${clear} C${outer} ${mid} ${x} ${mid} ${x} ${y}`);
  }
  const port = cx + edgeOffset(box.w, dx, Math.abs(dy));
  const mid = (edge + y) / 2;
  return curve(port, edge, `C${port} ${mid} ${x} ${mid} ${x} ${y}`);
}

function measureWire(d: string) {
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', d);
  return { path, length: path.getTotalLength() };
}

// Offset the existing route most at its midpoint, keeping both ends and their tangents.
function bendWire(d: string, bend?: { x: number; y: number }) {
  if (!bend || (!bend.x && !bend.y)) return d;
  const { path, length } = measureWire(d);
  const steps = Math.min(80, Math.max(16, Math.ceil(length / 8)));
  const start = path.getPointAtLength(0);
  let result = `M${start.x} ${start.y}`;
  let prev = start;
  for (let i = 1; i <= steps; i++) {
    const t = i / steps;
    const p = path.getPointAtLength(t * length);
    const weight = Math.sin(Math.PI * t) ** 2;
    p.x += bend.x * weight;
    p.y += bend.y * weight;
    if (i > 1) result += ` Q${prev.x} ${prev.y} ${(p.x + prev.x) / 2} ${(p.y + prev.y) / 2}`;
    prev = p;
  }
  return result + ` L${prev.x} ${prev.y}`;
}

// Sample the final paths so manual bends and folded chapters use the same crossings.
function bridgeWires(routes: ComputedOuterWire[]) {
  if (routes.length < 2 || typeof SVGPathElement === 'undefined' || !SVGPathElement.prototype.getTotalLength) {
    return routes.map(route => ({ ...route, bridges: '' }));
  }
  const wires = routes.map((route, index) => {
    const { path, length } = measureWire(route.d);
    const count = Math.max(1, Math.ceil(length / 6));
    const step = length / count;
    const points = Array.from({ length: count + 1 }, (_, i) => path.getPointAtLength(i * step));
    return { route, index, path, length, step, points, crossings: [] as number[] };
  });
  const segments = wires.flatMap(wire => wire.points.slice(1).map((end, i) => {
    const start = wire.points[i];
    return { wire, i, start, dx: end.x - start.x, dy: end.y - start.y,
      left: Math.min(start.x, end.x), right: Math.max(start.x, end.x),
      top: Math.min(start.y, end.y), bottom: Math.max(start.y, end.y) };
  })).sort((a, b) => a.left - b.left);

  for (const [i, a] of segments.entries()) {
    for (let j = i + 1; j < segments.length && segments[j].left <= a.right; j++) {
      const b = segments[j];
      if (a.wire === b.wire || a.bottom < b.top || b.bottom < a.top) continue;
      const det = a.dx * b.dy - a.dy * b.dx;
      if (Math.abs(det) <= .45 * a.wire.step * b.wire.step) continue;
      const x = b.start.x - a.start.x, y = b.start.y - a.start.y;
      const u = (x * b.dy - y * b.dx) / det, v = (x * a.dy - y * a.dx) / det;
      if (u < 0 || u >= 1 || v < 0 || v >= 1) continue;
      const s = (a.i + u) * a.wire.step, t = (b.i + v) * b.wire.step;
      if (Math.min(s, t, a.wire.length - s, b.wire.length - t) < 14) continue;
      // The later SVG path paints over the earlier one, independent of hover.
      if (a.wire.index > b.wire.index) a.wire.crossings.push(s);
      else b.wire.crossings.push(t);
    }
  }

  return wires.map(({ route, path, points, step, crossings }) => {
    if (!crossings.length) return { ...route, bridges: '' };
    let d = `M${points[0].x} ${points[0].y}`, bridges = '', i = 1, last = -Infinity;
    for (const s of crossings.sort((a, b) => a - b)) {
      if (s - last < 15) continue;
      const a = path.getPointAtLength(s - 6), b = path.getPointAtLength(s + 6);
      const dx = b.x - a.x, dy = b.y - a.y;
      const sign = (Math.abs(dx) > Math.abs(dy) ? dx : dy) < 0 ? -1 : 1;
      const arc = `${a.x} ${a.y} Q${(a.x + b.x) / 2 + sign * dy} ${(a.y + b.y) / 2 - sign * dx} ${b.x} ${b.y}`;
      for (; i * step < s - 6; i++) d += ` L${points[i].x} ${points[i].y}`;
      d += ' L' + arc;
      bridges += ' M' + arc;
      i = Math.ceil((s + 6) / step);
      last = s;
    }
    for (; i < points.length; i++) d += ` L${points[i].x} ${points[i].y}`;
    return { ...route, d, bridges };
  });
}

// Positions are relative to the top centre of the attached block.
type NoteDrag = {
  key: string; element: HTMLElement; box: BoxRect; peers: BoxRect[]; from: number; item?: GraphAttachment;
};

function noteKey(item: Element) {
  return (item.parentElement as HTMLElement).dataset.noteId + (item.classList.contains('kb-related-top') ? ':top' : ':bottom');
}

function measureFrom(group: Element, zoom: number) {
  const box = group.getBoundingClientRect();
  return (item: Element) => {
    const rect = item.getBoundingClientRect();
    return { x: (rect.left + rect.width / 2 - box.left - box.width / 2) / zoom,
      y: (rect.top + rect.height / 2 - box.top) / zoom, w: rect.width / zoom, h: rect.height / zoom };
  };
}

function placeNote(note: NoteDrag, dx: number, dy: number, zoom: number, release: boolean, bounds: BoxRect) {
  const { box, peers, key } = note;
  const guides: string[] = [];
  function snap(axis: 'x' | 'y', value: number) {
    const size = axis === 'x' ? 'w' : 'h';
    const other = axis === 'x' ? 'y' : 'x';
    let best = 5 / zoom, result = value, guide = '';
    for (const peer of peers) {
      for (const k of [0, -.5, .5]) {
        const line = peer[axis] + peer[size] * k;
        const candidate = line - box[size] * k;
        const distance = Math.abs(candidate - value);
        if (distance >= best || Math.abs(candidate - bounds[axis]) > bounds[size]) continue;
        best = distance;
        result = candidate;
        guide = axis === 'x' ? `M${line} ${peer[other]} V${box.y + dy}` : `M${peer[other]} ${line} H${box.x + dx}`;
      }
    }
    if (guide) guides.push(guide);
    return Math.min(bounds[axis] + bounds[size], Math.max(bounds[axis] - bounds[size], result));
  }
  const x = snap('x', box.x + dx), y = snap('y', box.y + dy);
  const point = { key, x, y, guide: guides.join(' ') };
  return release ? { ...point, ...clearNote({ ...box, x, y }, peers, bounds, .25) } : point;
}

function clearNote(box: BoxRect, peers: BoxRect[], bounds: BoxRect, tolerance = 0) {
  const { x, y } = box;
  function overlaps(peer: BoxRect, px: number, py: number) {
    const w = Math.min(box.w, peer.w, (box.w + peer.w) / 2 - Math.abs(px - peer.x));
    const h = Math.min(box.h, peer.h, (box.h + peer.h) / 2 - Math.abs(py - peer.y));
    return w > 0 && h > 0 && w * h > tolerance * Math.min(box.w * box.h, peer.w * peer.h);
  }
  const obstacles = peers.filter(p => overlaps(p, x, y));
  if (!obstacles.length) return;
  const xs = [x], ys = [y];
  for (const p of obstacles) {
    for (const sign of [-1, 1]) {
      xs.push(p.x + sign * ((box.w + p.w) / 2 + 8));
      ys.push(p.y + sign * ((box.h + p.h) / 2 + 8));
    }
  }
  const candidates = xs.flatMap(x => ys.map(y => ({ x, y })));
  const distance = (p: { x: number; y: number }) => Math.hypot(p.x - x, p.y - y);
  const free = candidates.sort((a, b) => distance(a) - distance(b)).find(p =>
    Math.abs(p.x - bounds.x) <= bounds.w && Math.abs(p.y - bounds.y) <= bounds.h &&
    !peers.some(peer => overlaps(peer, p.x, p.y)));
  return free;
}

function normalizeTopicName(name: string): string {
  return name.replace(/\s+/g, '').toLowerCase();
}

function computeInnerWiresForCard(stepsEl: HTMLElement, block: AdaptedBlock): InnerWireResult {
  const groups = stepsEl.querySelectorAll<HTMLElement>('.kb-pointgroup');
  groups.forEach(group => {
    group.style.paddingTop = '';
  });

  const measureBoxes = () => {
    const stepsRect = stepsEl.getBoundingClientRect();
    const pointMap = new Map<string, BoxRect & { col: number; name: string }>();
    const groupTopMap = new Map<number, number>();

    const stepCols = stepsEl.querySelectorAll<HTMLElement>('.kb-step');
    stepCols.forEach((stepEl, colIdx) => {
      const pg = stepEl.querySelector<HTMLElement>('.kb-pointgroup');
      if (pg) {
        const points = pg.querySelectorAll<HTMLElement>('[data-point]');
        if (points.length > 0) {
          const firstRect = points[0].getBoundingClientRect();
          groupTopMap.set(colIdx, firstRect.top - stepsRect.top + stepsEl.scrollTop);
        }
      }
    });

    const stepByCol = new Map<number, AdaptedStep>();
    block.steps.forEach((s, idx) => stepByCol.set(idx, s));

    stepCols.forEach((stepEl, colIdx) => {
      const stepData = stepByCol.get(colIdx);
      const nameByCode = new Map<string, string>();
      stepData?.atoms.forEach(a => nameByCode.set(a.atom.code, a.atom.name));

      const points = stepEl.querySelectorAll<HTMLElement>('[data-point]');
      points.forEach(el => {
        const code = el.dataset.point;
        if (!code) return;
        const r = el.getBoundingClientRect();
        pointMap.set(code, {
          x: r.left - stepsRect.left + stepsEl.scrollLeft,
          y: r.top - stepsRect.top + stepsEl.scrollTop,
          w: r.width,
          h: r.height,
          col: colIdx,
          name: nameByCode.get(code) ?? code,
        });
      });
    });

    return { pointMap, groupTopMap };
  };

  const allLines = block.steps.flatMap(step =>
    step.intraLines.map((line, idx) => ({
      ...line,
      key: `${step.id}:${line.from_atom_code}->${line.to_atom_code}:${idx}`,
    }))
  );

  // First pass: check multi-step horizontal wires that would pass across intermediate step point groups.
  const firstMeasure = measureBoxes();
  const extraPadByCol = new Map<number, number>();
  for (const line of allLines) {
    const a = firstMeasure.pointMap.get(line.from_atom_code);
    const b = firstMeasure.pointMap.get(line.to_atom_code);
    if (!a || !b || Math.abs(b.col - a.col) <= 1) continue;
    const minCol = Math.min(a.col, b.col);
    const maxCol = Math.max(a.col, b.col);
    const corridorTop = Math.min(a.y + a.h / 2, b.y + b.h / 2);
    const targetTop = Math.max(corridorTop - 16, 48);
    for (let c = minCol + 1; c < maxCol; c++) {
      const currentTop = firstMeasure.groupTopMap.get(c);
      if (currentTop !== undefined && currentTop < targetTop + 26) {
        const need = Math.ceil(targetTop + 26 - currentTop);
        extraPadByCol.set(c, Math.max(extraPadByCol.get(c) ?? 0, need));
      }
    }
  }

  if (extraPadByCol.size > 0) {
    const stepCols = stepsEl.querySelectorAll<HTMLElement>('.kb-step');
    extraPadByCol.forEach((padPx, colIdx) => {
      const pg = stepCols[colIdx]?.querySelector<HTMLElement>('.kb-pointgroup');
      if (pg) {
        pg.style.paddingTop = `${Math.min(padPx, 160)}px`;
      }
    });
  }

  const { pointMap, groupTopMap } = extraPadByCol.size > 0 ? measureBoxes() : firstMeasure;
  const wires: ComputedInnerWire[] = [];
  const sameStepLaneByCol = new Map<number, number>();
  let multiStepLane = 0;

  for (const line of allLines) {
    const a = pointMap.get(line.from_atom_code);
    const b = pointMap.get(line.to_atom_code);
    if (!a || !b) continue;

    let d = '';
    if (a.col === b.col) {
      const lane = sameStepLaneByCol.get(a.col) ?? 0;
      sameStepLaneByCol.set(a.col, lane + 1);
      const rightEdge = Math.max(a.x + a.w, b.x + b.w);
      const bend = rightEdge + 8 + lane * 6;
      const y1 = a.y + a.h / 2;
      const y2 = b.y + b.h / 2;
      d = roundedOrthoPath(
        [
          [a.x + a.w, y1],
          [bend, y1],
          [bend, y2],
          [b.x + b.w, y2],
        ],
        6
      );
    } else if (Math.abs(b.col - a.col) === 1) {
      const goRight = b.col > a.col;
      const x1 = goRight ? a.x + a.w : a.x;
      const y1 = a.y + a.h / 2;
      const x2 = goRight ? b.x : b.x + b.w;
      const y2 = b.y + b.h / 2;
      const midX = (x1 + x2) / 2;
      d = `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${midX.toFixed(1)} ${y1.toFixed(1)}, ${midX.toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`;
    } else {
      const goRight = b.col > a.col;
      const x1 = goRight ? a.x + a.w : a.x;
      const y1 = a.y + a.h / 2;
      const x2 = goRight ? b.x : b.x + b.w;
      const y2 = b.y + b.h / 2;
      const minCol = Math.min(a.col, b.col);
      const maxCol = Math.max(a.col, b.col);
      let safeTop = Math.min(y1, y2) - 14;
      for (let c = minCol + 1; c < maxCol; c++) {
        const gTop = groupTopMap.get(c);
        if (gTop !== undefined) {
          safeTop = Math.min(safeTop, gTop - 10);
        }
      }
      const laneY = Math.max(12, safeTop - (multiStepLane % 4) * 7);
      multiStepLane++;
      const stub = goRight ? 10 : -10;
      d = roundedOrthoPath(
        [
          [x1, y1],
          [x1 + stub, y1],
          [x1 + stub, laneY],
          [x2 - stub, laneY],
          [x2 - stub, y2],
          [x2, y2],
        ],
        8
      );
    }

    if (d) {
      wires.push({
        key: line.key,
        d,
        kind: line.kind,
        fromName: a.name,
        toName: b.name,
        reason: line.reason,
      });
    }
  }

  return {
    width: Math.max(stepsEl.scrollWidth, stepsEl.clientWidth),
    height: Math.max(stepsEl.scrollHeight, stepsEl.clientHeight),
    wires,
  };
}

function useWireTooltip() {
  const [tooltip, setTooltip] = useState<TooltipState | null>(null);
  function showTooltip(event: ReactMouseEvent<SVGElement>, title: string, body: string, bounds?: { top: number; bottom: number }) {
    let y = Math.min(event.clientY + 12, window.innerHeight - 100);
    let above = false;
    if (bounds && y < bounds.bottom + 12 && y + 88 > bounds.top - 12) {
      above = bounds.top > 112 && (event.clientY - bounds.top < 120 || bounds.bottom > window.innerHeight - 112);
      if (above) y = bounds.top - 12;
      else if (bounds.bottom < window.innerHeight - 112) y = bounds.bottom + 12;
    }
    setTooltip({
      title, body, above,
      x: Math.max(12, Math.min(event.clientX + 12, window.innerWidth - 372)),
      y: Math.max(12, y),
    });
  }
  const hideTooltip = () => setTooltip(null);
  const tooltipElement = tooltip && (
    <div className="kb-edge-tooltip show" style={{ left: tooltip.x, top: tooltip.y, translate: tooltip.above ? '0 -100%' : undefined }} role="tooltip">
      <div className="kb-tt-head">{tooltip.title}</div>{tooltip.body}
    </div>
  );
  return { showTooltip, hideTooltip, tooltipElement };
}

const domainIcons = [BookOpen, Graph, Bank, Database, Stack, ChartLineUp];

function DomainIcon({ block }: { block: AdaptedBlock }) {
  const Icon = domainIcons[Math.abs(block.domainId ?? 0) % domainIcons.length];
  return <span className="kb-domain-icon" aria-hidden="true"><Icon size={15} weight="duotone" /></span>;
}

function ProgressTally({ state, label }: { state: BlockLearningState; label: string }) {
  const { status, completedSteps, totalSteps } = state;
  return <span className="kb-tally" title={label}>
    {status === 'completed' ? <Check size={14} weight="bold" /> : (
      <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <circle cx="8" cy="8" r="6" stroke="currentColor" opacity=".23" strokeWidth="1.5" />
        {completedSteps > 0 && <circle cx="8" cy="8" r="6" stroke="currentColor" strokeWidth="1.5"
          pathLength="1" strokeDasharray={`${completedSteps / totalSteps} 1`} transform="rotate(-90 8 8)" strokeLinecap="round" />}
      </svg>
    )}{completedSteps}/{totalSteps}
  </span>;
}

function PlanButton({ selected, compact, onClick }: { selected: boolean; compact?: boolean; onClick: () => void }) {
  const label = selected ? t('移出计划') : t('加入计划');
  const Icon = selected ? Check : Plus;
  return <button type="button" className={compact ? 'kb-icon-btn' : 'kb-plan-toggle'} aria-pressed={selected}
    aria-label={label} title={label} onClick={event => { event.stopPropagation(); onClick(); }}>
    <Icon size={15} />{!compact && (selected ? t('已加入') : label)}
  </button>;
}

const RETENTION_LABELS = {
  fresh: '✓ 满血 {0}%',
  fading: '⏳ 褪色 {0}%',
  rusty: '🌫️ 生锈 {0}%',
} as const;

const RECHARGE_CANVAS_TOP_INSET = 68;
const tones = {
  done: ['已完成', '#16a079'], started: ['学习中', '#497de0'], weak: ['需巩固', '#df6061'],
  due: ['待复习', '#d89525'], doubt: ['有疑问', '#9570d7'], passed: ['已通过', '#16a079'],
} as const;
type Tone = keyof typeof tones;

function CanvasCard({
  block, box, state, interest, progress, blocker, tone, className, cardMode, expanded, selected, inProjectPath,
  retention, assessmentReviewDue, justRecharged, onRecharge, onToggle, onPlan, onFullscreen, onOpenBlockChat,
  onHover, previewId, showCode, growingFrom, onAdjust, onLocate, canPreview, feedbackSelected, suggestedNext, unread,
}: {
  block: AdaptedBlock;
  box: BoxRect;
  state: BlockLearningState;
  interest: boolean;
  progress?: string;
  blocker: AdaptedBlock | undefined;
  tone?: Tone;
  className: string;
  cardMode?: KnowledgeBuilderGraphProps['cardMode'];
  expanded: boolean;
  selected: boolean;
  inProjectPath: boolean;
  retention?: BlockRetentionMap[number];
  assessmentReviewDue?: boolean;
  justRecharged?: boolean;
  onRecharge?: () => void;
  onToggle: () => void;
  onPlan?: () => void;
  onFullscreen: () => void;
  onOpenBlockChat?: KnowledgeBuilderGraphProps['onOpenBlockChat'];
  onHover: (id: number | null) => void;
  previewId: string;
  showCode: boolean;
  growingFrom?: AdaptedBlock;
  onAdjust?: () => void;
  onLocate?: () => void;
  canPreview?: boolean;
  feedbackSelected?: boolean;
  suggestedNext?: boolean;
  unread: boolean;
}) {
  const stageStatus = state.stageProgress?.status;
  const stageReviewDue = !interest && !!state.stageProgress?.review_atom_id;
  const readyForRecall = stageReviewDue || assessmentReviewDue;
  const openAssessmentReview = cardMode === 'study' && assessmentReviewDue && !stageReviewDue ? onRecharge : undefined;
  const ulp = state.stageProgress?.ulp;
  const teachingLabel = ulp && t({ practice: '跟练中', applied: '已完成变式', recheck: '待复查' }[ulp]);
  const lessonLabel = interest ? t(state.status === 'completed' ? '已了解'
    : stageStatus === 'exploring' || state.completedSteps > 0 ? '探索中' : '未探索')
    : readyForRecall || stageStatus === 'due' ? t('待闭卷回血') : stageStatus === 'mastered' ? t('长期掌握')
    : stageStatus === 'initial' ? t('初通完成') : stageStatus === 'exploring' && !ulp ? t('学习中') : undefined;
  const stageLabel = teachingLabel || lessonLabel;
  const status = stageLabel ?? t({ completed: '已掌握', ready: '可学', locked: '前置锁定' }[state.status]);
  const progressLabel = blocker
    ? t('需先学：{0}', { 0: blocker.shortTitle })
    : t(progress === 'review' || progress === 'recheck' ? '按学习状态估算：{0} / {1} 步' : '{0} / {1} 步', {
      0: state.completedSteps, 1: state.totalSteps,
    });
  const canResume = (!!ulp || stageStatus === 'exploring' || !unread) && state.status !== 'completed';
  const actionLabel = cardMode === 'study' && (openAssessmentReview || onOpenBlockChat) ? t(readyForRecall ? '闭卷回血' : canResume ? '继续学习' : '进入学习')
    : cardMode === 'scope' ? t('选择') : undefined;
  const onStudy = openAssessmentReview ?? (onOpenBlockChat && (() => onOpenBlockChat(block.id, block)));
  const separateStudy = onAdjust ?? onLocate ?? (canPreview ? onToggle : undefined);
  const onActivate = separateStudy ?? (cardMode === 'study' ? onStudy : cardMode === 'scope' ? onPlan : onToggle);
  const ScopeIcon = selected ? Check : Plus;
  const action = cardMode === 'study' ? <>{actionLabel}<ArrowRight size={14} aria-hidden="true" /></>
    : <><ScopeIcon size={13} />{selected ? t('已选择') : actionLabel}</>;
  const tintLabel = tone && t(tones[tone][0]);
  const reviewLabel = state.stageProgress?.ulp_review_due && ulp !== 'recheck' && !readyForRecall && stageStatus !== 'due' ? t('待复查') : undefined;
  const details = [teachingLabel && lessonLabel, reviewLabel].filter(Boolean).join(' · ');
  const accessibilityLabel = [showCode ? block.code : '', block.shortTitle, tintLabel, unread ? t('未读') : '', status, details, ulp && !blocker && !state.stageProgress?.completed_step_ids?.length ? '' : progressLabel,
    block.hasSourceAlignment ? t('原文已对齐') : '', inProjectPath ? t('当前项目路径中的知识块') : '', onAdjust ? t('提出修改意见') : onLocate ? t('打开原文') : canPreview ? t('预览知识块') : actionLabel]
    .filter(Boolean).join(' · ');
  const memoryLabel = retention && t(RETENTION_LABELS[retention.state], { 0: retention.retention });
  const canRecharge = retention && retention.state !== 'fresh' && onRecharge;
  return (
    <article className={`kb-card ${className}${justRecharged && retention?.state === 'fresh' ? ' kb-retention-bloom' : ''}`}
      data-tinted={!!tone || undefined} data-block-id={block.id} data-state={state.status} data-depth={state.lockDepth} data-retention-state={retention?.state}
      data-in-project-path={inProjectPath || undefined} data-card-mode={cardMode} data-materialization-status="ready"
      data-materializing={!!growingFrom || undefined}
      data-feedback-selected={feedbackSelected || undefined} data-separate-study={!!(separateStudy && onStudy) || undefined}
      data-stage-progress={stageStatus} data-stage-recall={readyForRecall || undefined} data-suggested-next={suggestedNext || undefined}
      style={{ left: box.x, top: box.y, width: box.w, height: box.h, '--kb-color': block.color,
        '--kb-tint': tone && tones[tone][1], '--kb-retention-level': retention && `${retention.retention}%` } as CSSProperties}
      onMouseEnter={() => onHover(block.id)} onMouseLeave={() => onHover(null)}>
      <button type="button" className="kb-toggle" aria-expanded={onAdjust ? !!feedbackSelected : cardMode && !canPreview ? undefined : expanded}
        aria-haspopup={canPreview || onAdjust || !cardMode || (!onLocate && openAssessmentReview) ? 'dialog' : undefined}
        aria-controls={(!cardMode || canPreview) && expanded ? previewId : undefined} aria-pressed={cardMode === 'scope' ? selected : undefined}
        title={[block.domainTitle, block.shortTitle, tintLabel, teachingLabel, details].filter(Boolean).join(' · ')}
        aria-label={accessibilityLabel}
        disabled={!onActivate} onClick={onActivate} onDoubleClick={canPreview ? onStudy : undefined}>
        <span className="kb-card-heading">
          {!cardMode && (showCode ? <span className="kb-streaming-code">{block.code}</span> : <DomainIcon block={block} />)}
          <strong>{block.shortTitle}</strong>
          {unread && <span className="um-agent-unread-dot" aria-hidden="true" title={t('未读')} />}
        </span>
        <span className="kb-card-footer">
          {!cardMode && (block.hasSourceAlignment ? <span className="kb-source-aligned"><Check size={12} aria-hidden="true" />{t('原文已对齐')}</span>
            : <span className="kb-step-dots" aria-hidden="true">{state.dots.map((dot, index) => <i key={index} data-progress={dot} />)}</span>)}
          {blocker ? <span className="kb-lock" title={progressLabel}>
            <LockSimple size={12} /><span>{blocker.shortTitle}</span>
          </span> : (!cardMode || (cardMode === 'study' && teachingLabel)) && (stageLabel ? <span className="kb-stage-progress">{[stageLabel, teachingLabel && (readyForRecall || stageStatus === 'due') ? lessonLabel : reviewLabel].filter(Boolean).join(' · ')}</span>
            : <ProgressTally state={state} label={progressLabel} />)}
          {actionLabel && !separateStudy && <span className="kb-card-action" aria-hidden="true">{action}</span>}
        </span>
      </button>
      {separateStudy && onStudy && actionLabel && <button type="button" className="kb-card-action kb-card-learn"
        aria-label={`${actionLabel} · ${block.shortTitle}`} onClick={onStudy}>{action}</button>}
      {cardMode && block.narrativeSummary && <p className="kb-card-summary" title={block.narrativeSummary}>{block.narrativeSummary}</p>}
      {growingFrom && <span className="kb-card-placeholder" aria-hidden="true">
        <span className="kb-toggle"><GrowingCardContent block={growingFrom} label={t('生长中…')} /></span>
      </span>}
      {memoryLabel && (canRecharge ? <button type="button" className="kb-retention-badge" title={t('10 秒回血')}
        aria-label={t('10 秒回血：{0} · {1}', { 0: block.shortTitle, 1: memoryLabel })}
        aria-haspopup="dialog" onClick={onRecharge}>{cardMode ? t('10 秒回血') : memoryLabel}</button>
        : !cardMode && <span className="kb-retention-badge">{memoryLabel}</span>)}
      {!cardMode && <div className="kb-quick-actions">
        {onPlan && <PlanButton selected={selected} compact onClick={onPlan} />}
        {onOpenBlockChat && <button type="button" className="kb-quick-chat" title={t('进入小宇学习')} aria-label={t('进入小宇学习')}
          onClick={() => onOpenBlockChat(block.id, block)}><ChatCircleDots size={13} aria-hidden="true" />{t('进入小宇')}</button>}
        <button type="button" className="kb-icon-btn" title={t('全屏查看步骤图')} aria-label={t('全屏查看步骤图')}
          onClick={event => { event.stopPropagation(); onFullscreen(); }}><ArrowsOutSimple size={15} /></button>
      </div>}
    </article>
  );
}

function GrowingCardContent({ block, label, failed }: { block: AdaptedBlock; label: string; failed?: boolean }) {
  return <>
    <span className="kb-card-heading"><strong>{block.shortTitle}</strong></span>
    <span className="kb-growing-card-footer">
      {!failed && <span className="kb-growing-shimmer" aria-hidden="true" />}
      <span className="kb-growing-label">{label}</span>
    </span>
  </>;
}

function GrowingCanvasCard({ block, box, className, priorityPending, onPrioritize, onHover }: {
  block: AdaptedBlock;
  box: BoxRect;
  className: string;
  priorityPending: boolean;
  onPrioritize?: () => void;
  onHover: (id: number | null) => void;
}) {
  const failed = block.materializationStatus === 'failed' && !priorityPending;
  const prioritized = priorityPending || (!failed && block.prioritized);
  const label = prioritized ? t('优先为你生成中…') : failed ? t('重试生成本块')
    : block.materializationStatus === 'generating' || !onPrioritize ? t('生长中…') : t('点击优先生成');
  return <article className={`kb-card kb-growing-card ${className}`} data-block-id={block.id}
    data-materialization-status={block.materializationStatus} data-prioritized={prioritized || undefined}
    style={{ left: box.x, top: box.y, width: box.w, height: box.h }}
    onMouseEnter={() => onHover(block.id)} onMouseLeave={() => onHover(null)}>
    <button type="button" className="kb-toggle" disabled={!onPrioritize || prioritized} onClick={onPrioritize}
      aria-label={`${block.code} · ${block.shortTitle} · ${label}`} title={failed ? block.materializationError : undefined}>
      <GrowingCardContent block={block} failed={failed} label={label} />
    </button>
  </article>;
}

type CanvasView = { left: number; top: number; w: number; h: number };

function BlockPreview({ block, blockers, id, box, view, selected, onClose, onJump, onStudy, onPlan, onFullscreen, onOpenBlockChat, onLocate, studyLabel }: {
  block: AdaptedBlock; blockers: AdaptedBlock[]; id: string; box: BoxRect; view: CanvasView; selected: boolean;
  onClose: () => void; onJump: (id: number) => void; onStudy?: () => void; onPlan?: () => void; onFullscreen?: () => void;
  onOpenBlockChat?: KnowledgeBuilderGraphProps['onOpenBlockChat'];
  onLocate?: () => void; studyLabel?: string;
}) {
  const ref = useRef<HTMLElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const resourceLabel = KNOWLEDGE_MICRO_LESSONS_ENABLED ? '微课件' : '资源与任务';
  useLayoutEffect(() => {
    const el = ref.current!;
    function measure() { setSize({ w: el.offsetWidth, h: el.offsetHeight }); }
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const anchor = { ...box, x: box.x - view.left, y: box.y - view.top };
  const visible = anchor.x < view.w && anchor.y < view.h && anchor.x + box.w > 0 && anchor.y + box.h > 0;
  const position = placeBlockPreview(anchor, view, size);
  let maxHeight = Math.max(0, view.h - 24);
  if (!onFullscreen && position.left < anchor.x + box.w && position.left + size.w > anchor.x) {
    const above = anchor.y > view.h - anchor.y - box.h;
    maxHeight = Math.max(0, (above ? anchor.y : view.h - anchor.y - box.h) - 24);
    position.top = above ? anchor.y - Math.min(size.h, maxHeight) - 12 : anchor.y + box.h + 12;
    position.left = Math.max(12, Math.min(view.w - size.w - 12, anchor.x + (box.w - size.w) / 2));
  }
  useEffect(() => {
    if (visible) ref.current?.focus({ preventScroll: true });
  }, [block.id, visible]);
  return (
    <section ref={ref} id={id} className="kb-popover" role="dialog" aria-labelledby={`${id}-title`} tabIndex={-1}
      style={{ ...position, maxHeight, visibility: visible ? 'visible' : 'hidden', '--kb-color': block.color } as CSSProperties}>
      <div className="kb-preview-header">
        <div className="kb-preview-domain"><DomainIcon block={block} />{block.domainTitle}</div>
        <div className="kb-preview-tools">
          {onFullscreen && !onOpenBlockChat && <button type="button" className="kb-icon-btn" title={t('全屏查看步骤图')} aria-label={t('全屏查看步骤图')} onClick={onFullscreen}><ArrowsOutSimple size={16} /></button>}
          <button type="button" className="kb-icon-btn" title={t('关闭预览')} aria-label={t('关闭预览')} onClick={onClose}><X size={16} /></button>
        </div>
        <h2 id={`${id}-title`}>{block.shortTitle}</h2>
      </div>
      <div className="kb-preview-body">
        {block.narrativeSummary && <p className="kb-preview-summary" title={block.narrativeSummary}>{block.narrativeSummary}</p>}
        {blockers.length > 0 && <div className="kb-prerequisites">
          <span><LockSimple size={13} /> {t('前置知识块')}</span>
          {blockers.map(parent => <button type="button" key={parent.id} onClick={() => onJump(parent.id)}>{parent.shortTitle}</button>)}
        </div>}
        <ol className="kb-preview-steps">{block.steps.map((step, index) => {
          const tiers = step.atoms.map(item => inferAtomDifficultyTier(item.atom).tier);
          const tier = tiers.includes('L3') ? 'L3' : tiers.includes('L2') ? 'L2' : tiers[0];
          const coreNames = step.atoms.filter(item => item.membership === 'core').map(item => item.atom.name);
          const question = !onFullscreen && step.title === block.shortTitle && step.atoms.find(item => item.membership === 'core')?.atom.point_question;
          const detail = step.branchCondition || coreNames.join(' · ') || step.role;
          return <li key={step.id}>
            <i data-tier={tier} aria-hidden="true" />
            <div>
              <small>{t('第 {0} 步', { 0: index + 1 })}{tier && ` · ${t({ L1: '基础', L2: '辨析', L3: '攻坚' }[tier])}`}</small>
              <strong>{question || step.title}</strong>{detail && detail !== step.title && <span title={detail}>{detail}</span>}
            </div>
          </li>;
        })}</ol>
      </div>
      <div className="kb-preview-footer">
        {onOpenBlockChat && <>
          <button type="button" className="kb-start" onClick={() => onOpenBlockChat(block.id, block)}>
            <ChatCircleDots size={15} aria-hidden="true" />{t(onFullscreen ? '一键进入小宇学习' : '进入学习')}
          </button>
          {onFullscreen && <button type="button" className="kb-preview-action" onClick={onFullscreen}>
            <ArrowsOutSimple size={15} aria-hidden="true" />{t('全屏查看步骤图')}
          </button>}
        </>}
        {onStudy && <button type="button" className={onOpenBlockChat ? 'kb-preview-action' : 'kb-start'} onClick={onStudy}>
          {studyLabel ?? t(onOpenBlockChat ? resourceLabel : '开始学习')}
        </button>}
        {onLocate && <button type="button" className="kb-locate" onClick={onLocate}>{t('查看对应阶段')}</button>}
        {onPlan && <PlanButton selected={selected} onClick={onPlan} />}
      </div>
    </section>
  );
}

function CanvasMinimap({ geometry, states, view, highlighted, focused, viewportRef, autoHide }: {
  autoHide?: boolean;
  geometry: ReturnType<typeof computeCanvasGeometry>;
  states: Map<number, BlockLearningState>;
  view: CanvasView; highlighted: Set<number>; focused: number | null;
  viewportRef: RefObject<HTMLDivElement | null>;
}) {
  const offset = useRef<{ x: number; y: number } | null>(null);
  const position = [view.left, view.top, geometry.width, geometry.height].join(':');
  const [idleAt, setIdleAt] = useState<string>();
  useEffect(() => {
    if (!autoHide) return;
    const timer = window.setTimeout(() => setIdleAt(position), 1800);
    return () => window.clearTimeout(timer);
  }, [autoHide, position]);
  const w = Math.max(geometry.width, view.w, 1);
  const h = Math.max(geometry.height, view.h, 1);
  function mapPoint(event: ReactPointerEvent<SVGSVGElement>) {
    const matrix = event.currentTarget.getScreenCTM()!;
    return new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
  }
  function pan(x: number, y: number) {
    if (offset.current) viewportRef.current?.scrollTo(x - offset.current.x, y - offset.current.y);
  }
  return (
    <div className="kb-minimap" data-auto={autoHide || undefined} data-idle={autoHide && idleAt === position || undefined}>
      <div className="kb-minimap-title"><MapTrifold size={13} />{t('小地图')}</div>
      <svg viewBox={`0 0 ${w} ${h}`} tabIndex={0} role="group" aria-label={t('小地图')}
        onPointerDown={event => {
          if (event.button !== 0) return;
          event.preventDefault();
          const point = mapPoint(event);
          const inside = (event.target as Element).classList.contains('kb-mini-view');
          offset.current = inside ? { x: point.x - view.left, y: point.y - view.top } : { x: view.w / 2, y: view.h / 2 };
          event.currentTarget.setPointerCapture(event.pointerId);
          pan(point.x, point.y);
        }}
        onPointerMove={event => { if (offset.current) { const p = mapPoint(event); pan(p.x, p.y); } }}
        onLostPointerCapture={() => { offset.current = null; }}
        onKeyDown={event => {
          const directions: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
          const delta = directions[event.key];
          if (delta) { event.preventDefault(); viewportRef.current?.scrollBy(delta[0] * view.w / 2, delta[1] * view.h / 2); }
        }}>
        {[...geometry.blockBoxes].map(([id, rect]) => (
          <rect key={id} x={rect.x} y={rect.y} width={rect.w} height={rect.h} rx={12}
            className={`kb-mini-block ${highlighted.has(id) ? 'highlighted' : ''} ${focused === id ? 'focused' : ''}`}
            data-state={states.get(id)!.status} />
        ))}
        <rect className="kb-mini-view" x={view.left} y={view.top} width={view.w} height={view.h} rx={12} />
      </svg>
    </div>
  );
}
interface FullscreenBlockProps {
  block: AdaptedBlock;
  tree: KnowledgeTreeBuildDetail;
  stepProgress?: Pick<BlockLearningState, 'completedSteps'>;
  onJump?: (id: number) => void;
  onClose: () => void;
  onReset?: () => void;
  onStudyBlock?: KnowledgeBuilderGraphProps['onStudyBlock'];
  onOpenBlockChat?: KnowledgeBuilderGraphProps['onOpenBlockChat'];
}

export function FullscreenBlock({ block, tree, stepProgress, onJump, onClose, onReset, onStudyBlock, onOpenBlockChat }: FullscreenBlockProps) {
  const uid = useId();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const stepsRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const [innerResult, setInnerResult] = useState<InnerWireResult | null>(null);
  const { showTooltip, hideTooltip, tooltipElement } = useWireTooltip();
  const resources = tree.blocks.find(item => item.id === block.id)?.resources ?? [];
  const topicGroups = useMemo(() => {
    const baseline = tree.requirements?.baseline_summary as Partial<BaselineSummary> | undefined;
    return [
      { kind: 'gap', label: '重点强化', topics: baseline?.gap_topics },
      { kind: 'entry', label: '推荐切入', topics: tree.requirements?.suggested_entry_topics },
      { kind: 'known', label: '已有基础', topics: baseline?.known_topics },
    ].map(group => ({
      ...group,
      topics: Array.isArray(group.topics) ? group.topics.filter((topic): topic is string => typeof topic === 'string')
        .map(name => ({ name, normalized: normalizeTopicName(name) })).filter(topic => topic.normalized) : [],
    }));
  }, [tree.requirements]);

  useLayoutEffect(() => {
    const dialog = dialogRef.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);

  useLayoutEffect(() => {
    const dialog = dialogRef.current!;
    const steps = stepsRef.current!;
    dialog.scrollTop = 0;
    steps.scrollLeft = 0;
    const measure = () => {
      // The previous SVG span may be wider than the lanes after a window resize.
      const svg = svgRef.current;
      if (svg) svg.style.display = 'none';
      const result = computeInnerWiresForCard(steps, block);
      if (svg) svg.style.display = '';
      setInnerResult(result);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(steps);
    steps.querySelectorAll('.kb-step').forEach(step => observer.observe(step));
    return () => observer.disconnect();
  }, [block]);

  const markerInner = `${uid}-arrow-in`;
  const markerInnerBi = `${uid}-arrow-in-bi`;

  return (
    <dialog
      ref={dialogRef}
      className="kb-fullscreen is-fullscreen"
      aria-labelledby={`${uid}-title`}
      onCancel={event => {
        event.preventDefault();
        onClose();
      }}
    >
      <header className="kb-fullscreen-bar">
        <strong id={`${uid}-title`}>{block.code} · {block.shortTitle}</strong>
        <div className="kb-card-actions">
          {onOpenBlockChat && <button type="button" className="kb-fullscreen-chat" onClick={() => onOpenBlockChat(block.id, block)}>
            <ChatCircleDots size={16} aria-hidden="true" />{t('进入小宇学习此块')}
          </button>}
          {onStudyBlock && <button type="button" className="kb-study-open" onClick={() => onStudyBlock(block.id)}>
            {t('资源与任务')}
          </button>}
          {onReset && <button type="button" className="kb-overview-btn" onClick={onReset}>
            <ArrowsInSimple size={14} /> {t('回到起点')}
          </button>}
          <button type="button" className="kb-fullscreen-btn" onClick={onClose}>
            <ArrowsInSimple size={14} /> {t('退出全屏')} (Esc)
          </button>
        </div>
      </header>
      {stepProgress && block.steps.length > 0 && <details className="kb-fullscreen-progress">
        <summary>{t('本块学习步骤')}<CaretDown size={16} aria-hidden="true" /></summary>
        <ol aria-label={t('本块学习步骤')}>
          {block.steps.map((step, index) => {
            const done = index < stepProgress.completedSteps;
            const current = index === stepProgress.completedSteps;
            return <li key={step.id} data-progress={done ? 'complete' : current ? 'current' : 'pending'}
              aria-current={current ? 'step' : undefined}>
              {done ? <Check size={13} aria-label={t('已完成')} /> : <i aria-hidden="true" />}
              <span>{t('第 {0} 步', { 0: step.stepIndex })} · {step.title}</span>
            </li>;
          })}
        </ol>
      </details>}
      <div className="kb-panel">
        <div className="kb-question">
          <span className="kb-type">{block.structureType}</span>
          {block.shapeTags.map(tag => <span key={tag} className="kb-type">{tag}</span>)}
        </div>
        {resources.length > 0 && <nav className="kb-card-resources" aria-label={t('资源与任务')}>
          {resources.map(resource => {
            const href = resource.source_kind === 'course' && resource.course_id
              ? `/course/${resource.course_id}` : resolvePublicAssetLink(resource.url, resource.locator);
            if (!href) return null;
            const trackLabel = resource.asset_track === 'spine' ? '主线' : resource.asset_track === 'spotlight'
              ? '神作' : resource.asset_track === 'wiki'
                ? (tree.region_pref === 'intl' ? 'Wikipedia 词条' : '专业开源 Wiki 词条') : '资源';
            return (
              <a key={resource.id} className="kb-card-resource-link" href={href} target="_blank" rel="noopener noreferrer">
                {trackLabel} · {resource.title}{resource.locator ? ` · ${resource.locator}` : ''} ↗
              </a>
            );
          })}
        </nav>}

        <div ref={stepsRef} className="kb-steps" aria-label={t('知识块步骤图')}>
          {innerResult && innerResult.wires.length > 0 && (
            <svg ref={svgRef} className="kb-wires innerwire" width={innerResult.width} height={innerResult.height} aria-hidden="true">
              <defs>
                <marker id={markerInner} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" fill="var(--kb-muted)" />
                </marker>
                <marker id={markerInnerBi} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" fill="var(--kb-accent)" />
                </marker>
              </defs>
              {innerResult.wires.map(wire => {
                const isContrast = wire.kind === 'contrast';
                const title = `${wire.fromName} ${isContrast ? '↔' : '→'} ${wire.toName} (${isContrast ? t('对比关联') : t('步骤推进')})`;
                const body = wire.reason || t('同块知识原子逻辑串联');
                return (
                  <g key={wire.key} className="edge-group"
                    onMouseEnter={event => showTooltip(event, title, body)}
                    onMouseMove={event => showTooltip(event, title, body)}
                    onMouseLeave={hideTooltip}>
                    <path className={`wire-main${isContrast ? ' bi' : ''}`} d={wire.d}
                      markerEnd={`url(#${isContrast ? markerInnerBi : markerInner})`} />
                    <path className="wire-hit" d={wire.d} />
                  </g>
                );
              })}
            </svg>
          )}

          {block.steps.map((step, index) => (
            <div key={step.id} className="kb-step" data-step-idx={step.stepIndex}>
              <h3>
                <em>{t('第 {0} 步', { 0: index + 1 })}{step.role ? ` · ${step.role}` : ''}</em>
                <br />
                {step.title}
              </h3>
              {step.branchCondition && <div className="kb-branch">{t('分支条件：{0}', { 0: step.branchCondition })}</div>}
              {step.dependencies.map(dep => {
                const label = t('🔗 需要先会：{0} · {1}', { 0: dep.sourceBlockCode, 1: dep.fromAtomName });
                const detail = dep.role ? `${label}（${dep.role}）` : label;
                return onJump ? <button key={dep.key} type="button" className="kb-dependency" title={dep.explanation || undefined}
                  onClick={() => {
                    hideTooltip();
                    onJump(dep.sourceBlockId);
                  }}>
                  {detail} →
                </button> : <div key={dep.key} className="kb-dependency" title={dep.explanation || undefined}>{detail}</div>;
              })}
              <div className="kb-pointgroup" data-step-group={step.stepIndex}>
                {step.atoms.map(item => {
                  const diff = inferAtomDifficultyTier(item.atom);
                  const hasAtomVideo = resources.some(resource => resource.atom === item.atom.id
                    && (resource.asset_track === 'spine' || resource.asset_track === 'spotlight'));
                  const atomName = normalizeTopicName(item.atom.name);
                  const difficultyLabel = t(diff.shortLabel);
                  return (
                    <div key={item.atom.id} data-point={item.atom.code} title={item.tooltip}
                      className={`kb-point kb-point--${diff.tier.toLowerCase()}${item.membership === 'extension' ? ' ext' : ''}`}
                      role={onStudyBlock ? 'button' : undefined}
                      tabIndex={onStudyBlock ? 0 : undefined}
                      aria-label={onStudyBlock ? `${item.atom.name}（${diff.label}，双击打开知识点与小宇伴学）` : undefined}
                      onDoubleClick={onStudyBlock ? () => onStudyBlock(block.id, item.atom.id) : undefined}
                      onKeyDown={onStudyBlock ? event => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault();
                          onStudyBlock(block.id, item.atom.id);
                        }
                      } : undefined}>
                      <div>{item.atom.name}</div>
                      <span className="kb-badges">
                        <span className={`kb-badge kb-diff-badge kb-diff-badge--${diff.tier.toLowerCase()}`}>{difficultyLabel}</span>
                        {diff.tier === 'L1' && <span className="kb-badge kb-point-action-hint">💬 {t('问小宇')}</span>}
                        {diff.tier !== 'L1' && hasAtomVideo && <span className="kb-badge kb-point-action-hint">🎬 视频</span>}
                        {topicGroups.map(group => {
                          const matched = atomName ? group.topics.filter(topic =>
                            atomName.includes(topic.normalized) || topic.normalized.includes(atomName)) : [];
                          return matched.length ? <span key={group.kind} className={`kb-badge kb-badge--${group.kind}`}
                            title={t('匹配主题：{0}', { 0: matched.map(topic => topic.name).join('、') })}>{t(group.label)}</span> : null;
                        })}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>

        <div className="kb-summary">
          <strong>{t('本块回答主线串联')}</strong>
          <p>{block.narrativeSummary || t('暂无主线串联说明')}</p>
        </div>
      </div>
      {tooltipElement}
    </dialog>
  );
}

export function KnowledgeBuilderGraph(props: KnowledgeBuilderGraphProps) {
  return <KnowledgeCanvas key={props.tree.id} {...props} />;
}

function KnowledgeCanvas({
  tree, centerInViewport, canvasControls, guided, blockProgress, stageProgress, headerLeftSlot, headerRightSlot, canvasTopSlot, renderFeedback, selectedBlockIds, onToggleBlockSelection, onStudyBlock,
  pathBlockIds, onLocateBlock, studyLabel, onOpenBlockChat, onAskBlocks, cardMode, canvasStatus,
  onPrioritizeBlock, pendingPriorityBlockIds,
  blockRetention, assessmentDueBlockIds, rechargedBlockIds, onRechargeBlock,
  onAdjustBlock, feedbackBlockId, viewportKey, returnFocus, graphSource, onSelectBlock, relatedChats, stageTitleByBlock, openedBlockIds, renderRelated, hasRelated, sidePanelOpen,
}: KnowledgeBuilderGraphProps) {
  const locale = useLocale();
  const uid = useId();
  const adapted = useMemo(() => adaptKnowledgeTree(tree, locale === 'en' ? t : undefined), [tree, locale]);
  const interest = isInterestLearning(tree);
  const streamingGraph = tree.requirements?.streaming_cold_start === true || tree.status === 'STREAMING';
  const building = tree.status === 'PENDING' || tree.status === 'RUNNING' || tree.status === 'STREAMING';
  const [observed, setObserved] = useState({ blocks: adapted.blockById, building });
  const [materializing, setMaterializing] = useState(new Map<number, AdaptedBlock | null>());
  if (observed.blocks !== adapted.blockById || observed.building !== building) {
    setObserved({ blocks: adapted.blockById, building });
    const changes = adapted.blocks.flatMap(block => {
      const previous = observed.blocks.get(block.id);
      const reveal = previous ? previous.materializationStatus !== 'ready' : building || observed.building;
      return reveal && block.materializationStatus === 'ready' ? [[block.id, previous ?? null] as const] : [];
    });
    if (changes.length) setMaterializing(new Map([...materializing, ...changes]));
  }
  useEffect(() => {
    if (!materializing.size) return;
    const timer = window.setTimeout(() => setMaterializing(new Map()), 1250);
    return () => window.clearTimeout(timer);
  }, [materializing]);
  const allEdges = useMemo(() => adapted.edges.filter(edge => edge.isRetained), [adapted.edges]);
  const fullLayout = useMemo(() => computeColumnLayout(adapted.blocks, allEdges), [adapted.blocks, allEdges]);
  const canFold = !!renderRelated && canvasControls && cardMode === 'study' && !renderFeedback && tree.status === 'COMPLETED';
  const chapters = useMemo(() => canFold ? graphChapters(fullLayout, stageTitleByBlock).map((chapter, index) => ({
    ...chapter, title: chapter.title || t('第 {0} 章', { 0: index + 1 }),
  })) : [], [canFold, fullLayout, stageTitleByBlock]);
  const [savedView] = useState<KnowledgeGraphViewport | undefined>(() => {
    if (!viewportKey) return;
    try {
      return JSON.parse(localStorage.getItem(viewportKey) ?? 'null',
        (key, value) => key === 'openChapterIds' ? new Set(value) : value) ?? undefined;
    } catch { return undefined; }
  });
  const latestView = useRef(savedView);
  useLayoutEffect(() => {
    if (!viewportKey) return;
    const save = () => {
      const view = latestView.current;
      if (!view) return;
      try {
        localStorage.setItem(viewportKey, JSON.stringify({ ...view, openChapterIds: view.openChapterIds && [...view.openChapterIds] }));
      } catch { /* Local storage unavailable. */ }
    };
    window.addEventListener('pagehide', save);
    return () => {
      window.removeEventListener('pagehide', save);
      save();
    };
  }, [viewportKey]);
  const [selection, setSelection] = useState<ReadonlySet<number>>();
  const [centeredChapterId, setCenteredChapterId] = useState(savedView?.centeredChapterId);
  const currentId = returnFocus?.blockId ?? openedBlockIds?.values().next().value;
  const openChapterIds = useMemo(() => {
    if (selection) return selection;
    const ids = new Set(savedView?.openChapterIds);
    if (chapters.length && (!savedView?.openChapterIds || returnFocus)) {
      const current = chapters.find(c => c.columns.some(col => col.blocks.some(b => b.id === currentId)));
      ids.add((current ?? chapters[0]).id);
    }
    return ids;
  }, [selection, savedView, chapters, currentId, returnFocus]);
  const { layout, activeEdges, folded } = useMemo(() => foldChapters(fullLayout, allEdges, chapters, openChapterIds),
    [fullLayout, allEdges, chapters, openChapterIds]);
  const [view, setView] = useState<CanvasView>({ left: 0, top: 0, w: 0, h: 0 });
  const { w, h } = view;
  const rechargeInset = canvasTopSlot && blockRetention && Object.keys(blockRetention).length ? RECHARGE_CANVAS_TOP_INSET : 0;
  const geometry = useMemo(() => computeCanvasGeometry(layout, rechargeInset, centerInViewport ? { w, h } : undefined, fullLayout.columns.length),
    [centerInViewport, layout, fullLayout.columns.length, w, h, rechargeInset]);
  const [zoomView, setZoomView] = useState(savedView);
  const [reading, setReading] = useState<{ id: number; zoom: number; width: number; left: number }>();
  const split = sidePanelOpen && reading && w < reading.width;
  const [draft, setDraft] = useState<{ x: number; y: number; item?: GraphAttachment; question?: string; fromCard?: boolean }>();
  const wire = useRef<SVGPathElement>(null);
  const [tool, setTool] = useState<{ kind: 'trace'; id: number } | { kind: 'select'; ids: number[]; box?: BoxRect }
    | { kind: 'source'; id: string; title: string; blockId?: number; before: CanvasSnapshot; overview?: CanvasSnapshot }>();
  const sourceTool = tool?.kind === 'source' ? tool : undefined;
  const { sources, linked, link, sourceMoved, pins, addPin, removePin, conversationId, questions, saveQuestions, setHoverSource,
    highlights, hoverSource, sourceBlocks, sourceAnchors, treeSources, positions, savePosition, resetPositions, resetWire, restoreMove } = useGraphLinks(tree, sourceTool?.id);
  const sourceIndex = Math.max(0, sourceBlocks.indexOf(sourceTool?.blockId ?? -1));
  const sourceTarget = sourceTool && !treeSources.isFetching ? sourceBlocks[sourceIndex] : undefined;
  const fitZoom = w && h ? Math.min(1, w / geometry.width, h / geometry.height) : 1;
  const minZoom = Math.min(.4, fitZoom);
  type CanvasSnapshot = KnowledgeGraphViewport & { relatedId?: number; reading?: typeof reading; draft?: typeof draft };
  const [beforeOverview, setBeforeOverview] = useState<CanvasSnapshot>();
  const chapterOverview = chapters.length > 0 && !openChapterIds.size;
  const initialZoom = renderRelated && canvasControls && !chapterOverview ? Math.max(chapters.length ? .7 : .8, fitZoom) : fitZoom;
  const zoom = zoomView?.zoom ?? (split ? reading.zoom : canvasControls && tree.status === 'COMPLETED' ? initialZoom : 1);
  const pendingZoom = useRef(zoomView);
  // Leave room to center the first or last chapter even at the edge of the canvas.
  const centered = chapters.find(c => c.id === centeredChapterId && openChapterIds.has(c.id));
  const first = centered && geometry.blockBoxes.get(centered.id);
  const last = centered && geometry.blockBoxes.get(centered.columns.at(-1)!.blocks[0].id);
  const centerX = first && last ? (first.x + last.x + last.w) / 2 : undefined;
  const mapX = canvasControls ? Math.max(0, w / 2 - (centerX ?? geometry.width / 2) * zoom) : 0;
  const panWidth = Math.max(w, mapX + geometry.width * zoom, mapX + (centerX ?? 0) * zoom + w / 2);
  const mapY = canvasControls ? Math.max(0, (h - geometry.height * zoom) / 2) : 0;
  const displayGeometry = useMemo(() => ({ ...geometry,
    width: panWidth, height: Math.max(h, geometry.height * zoom),
    blockBoxes: new Map([...geometry.blockBoxes].map(([id, box]) => [id,
      { x: box.x * zoom + mapX, y: box.y * zoom + mapY, w: box.w * zoom, h: box.h * zoom }])),
  }), [geometry, panWidth, h, zoom, mapX, mapY]);
  const zoomPercent = Math.round(zoom * 100);
  const compact = zoomPercent < 68;
  const feedbackBox = feedbackBlockId === undefined ? undefined : displayGeometry.blockBoxes.get(feedbackBlockId);
  const [movingPort, setMovingPort] = useState<{ key: string; x: number; y: number }>();
  const wirePoint = useCallback((key: string) => movingPort?.key === key ? movingPort : positions[key], [movingPort, positions]);
  const portKey = useCallback((edge: AdaptedEdge, id: number | 'bend') =>
    `wire:${folded.has(edge.from) ? 'c' : 'b'}${edge.from}:${folded.has(edge.to) ? 'c' : 'b'}${edge.to}:${edge.kind}:${id}`, [folded]);
  const routes = useMemo(() => bridgeWires(computeOuterWireRoutes({
    getPort: (edge, id) => wirePoint(portKey(edge, id)),
    ...geometry, headerBoxes: geometry.blockBoxes, activeEdges,
    blockBoxes: cardMode ? new Map([...geometry.blockBoxes].map(([id, box]) => [
      id, !(canFold && compact) && !folded.has(id) && adapted.blockById.get(id)?.narrativeSummary ? { ...box, h: box.h + SUMMARY_HEIGHT } : box,
    ])) : geometry.blockBoxes,
  }).map(route => ({ ...route, d: bendWire(route.d, wirePoint(portKey(route.edge, 'bend'))) }))),
  [activeEdges, geometry, cardMode, adapted.blockById, folded, portKey, wirePoint, canFold, compact]);
  const states = useMemo(() => deriveBlockStates(adapted.blocks, guided ? [] : allEdges, blockProgress, stageProgress, interest),
    [adapted.blocks, allEdges, guided, blockProgress, stageProgress, interest]);
  const suggestedNextId = returnFocus && states.get(returnFocus.blockId)?.status === 'completed' ? returnFocus.nextBlockId : undefined;
  const isStagePreview = tree.requirements?.stage_preview === 'finance_431_stage_preview';

  const [hoveredBlockId, setHoveredBlockId] = useState<number | null>(null);
  const [relatedId, setRelatedId] = useState(returnFocus?.blockId);
  const [colorMode, setColorMode] = useState('default');
  function blockTone(id: number): Tone | undefined {
    if (colorMode === 'progress') {
      const state = states.get(id)!;
      if (state.status === 'completed') return 'done';
      if (state.completedSteps || state.stageProgress || openedBlockIds?.has(id)) return 'started';
    }
    if (colorMode === 'weakness') {
      const memory = blockRetention?.[id]?.state;
      if (blockProgress?.[id] === 'review') return 'weak';
      if (stageProgress?.[id]?.review_atom_id || stageProgress?.[id]?.ulp_review_due || assessmentDueBlockIds?.has(id) || blockProgress?.[id] === 'recheck'
        || memory === 'rusty' || memory === 'fading') return 'due';
      if (questions[id]?.some(q => !q.understood)) return 'doubt';
      if (blockProgress?.[id] === 'supported' || stageProgress?.[id]?.status === 'mastered') return 'passed';
    }
  }
  const [noteFilter, setNoteFilter] = useState('all');
  const mainOnly = noteFilter === 'hidden';
  const questionsOnly = noteFilter === 'questions';
  const unresolved = useMemo(() => adapted.blocks.flatMap(block =>
    (questions[block.id] ?? []).filter(q => !q.understood).map((question, index) => ({ block, question, index }))), [adapted.blocks, questions]);
  const [reviewQuestion, setReviewQuestion] = useState<GraphQuestion>();
  const reviewIndex = Math.max(0, unresolved.findIndex(item => item.question === reviewQuestion));
  const review = questionsOnly ? unresolved[reviewIndex] : undefined;
  function reviewAt(index: number) {
    const item = unresolved[index];
    setDraft(undefined);
    setNoteFilter(item ? 'questions' : 'all');
    setReviewQuestion(item?.question);
    if (item) jumpToBlock(item.block.id);
  }
  function toggleQuestion(id: number, question: GraphQuestion) {
    const next = questions[id].filter(q => q !== question);
    if (question.understood) next.unshift({ text: question.text });
    else next.push({ ...question, understood: true });
    saveQuestions(id, next);
    if (review?.question === question) reviewAt(reviewIndex + 1 < unresolved.length ? reviewIndex + 1 : reviewIndex - 1);
  }
  const anchorId = reading?.id ?? relatedId ?? adapted.blocks.find(block => questions[block.id]?.length || linked(block.id))?.id
    ?? openedBlockIds?.values().next().value ?? adapted.blocks.find(block => block.hasSourceAlignment)?.id ?? adapted.blocks[0]?.id;
  const showRelated = renderRelated && cardMode === 'study' && tree.status === 'COMPLETED' && !renderFeedback && w > 0;
  const overview = showRelated && zoomPercent < 55;
  const [menuBlock, setMenuBlock] = useState<number>();
  const [chats, setChats] = useState<RelatedChat[]>([]);
  const picking = tool?.kind === 'select' && !tool.ids.length;
  const activeNoteId = compact && !draft?.fromCard ? hoveredBlockId : review?.block.id ?? anchorId;
  useEffect(() => {
    if (!showRelated || compact || mainOnly || draft || tool || reading || hoveredBlockId === null || folded.has(hoveredBlockId)) return;
    const timer = window.setTimeout(() => setRelatedId(hoveredBlockId), 350);
    return () => window.clearTimeout(timer);
  }, [showRelated, compact, mainOnly, draft, tool, reading, hoveredBlockId, folded]);
  const [hoveredEdge, setHoveredEdge] = useState<AdaptedEdge | null>(null);
  const [popoverBlockId, setPopoverBlockId] = useState<number | null>(null);
  const [fullscreenBlockId, setFullscreenBlockId] = useState<number | null>(null);
  const [flashBlockId, setFlashBlockId] = useState<number | null>(null);
  const flashTimer = useRef<number | undefined>(undefined);
  const viewportRef = useRef<HTMLDivElement>(null);
  const [returnedBlockId, setReturnedBlockId] = useState(returnFocus?.locate ? undefined : returnFocus?.blockId);
  const showingNext = returnedBlockId !== undefined && suggestedNextId !== undefined;
  const sourceFocus = sourceTool ?? (showingNext ? undefined : hoverSource);
  const positionedReturn = useRef<KnowledgeGraphReturn>(undefined);
  const locateMention = useEffectEvent((id: number) => jumpToBlock(id));
  const [search, setSearch] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const searchTrigger = useRef<HTMLButtonElement>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const { showTooltip, hideTooltip, tooltipElement } = useWireTooltip();
  const previewId = `${uid}-preview`;
  const previewBlock = popoverBlockId === null ? undefined : adapted.blockById.get(popoverBlockId);
  const fullscreenBlock = fullscreenBlockId === null ? undefined : adapted.blockById.get(fullscreenBlockId);
  const preview = (!cardMode || (showRelated && !tool && !draft)) && previewBlock?.materializationStatus === 'ready'
    && displayGeometry.blockBoxes.has(previewBlock.id) && !folded.has(previewBlock.id) ? previewBlock : undefined;
  const fullscreen = !cardMode && fullscreenBlock?.materializationStatus === 'ready' ? fullscreenBlock : undefined;
  const searchTerm = normalizeTopicName(search);
  const searchResults = useMemo(() => searchTerm ? adapted.blocks.filter(block =>
    [block.shortTitle, block.code, block.narrativeSummary, ...block.steps.flatMap(step => step.atoms.map(item => item.atom.name))]
      .some(value => normalizeTopicName(value).includes(searchTerm))) : [], [adapted.blocks, searchTerm]);

  function closeSearch() {
    setSearch('');
    setSearchOpen(false);
  }

  const focusId = tool ? null : hoveredBlockId ?? (draft ? null : reading?.id) ?? (cardMode ? flashBlockId ?? preview?.id ?? null : popoverBlockId);
  const focus = useMemo(() => {
    const blocks = new Set<number>();
    const edges = new Set<number>();
    if (tool?.kind === 'source') {
      for (const id of sourceBlocks) blocks.add(folded.get(id)?.id ?? id);
    } else if (tool?.kind === 'trace') {
      // Walk real prerequisites first, then project the path onto any collapsed chapters.
      const path = new Set([tool.id]);
      for (const id of path) {
        blocks.add(folded.get(id)?.id ?? id);
        for (const parent of states.get(id)?.prerequisiteIds ?? []) path.add(parent);
      }
      for (const edge of activeEdges) {
        if ((edge.members ?? [edge]).some(e => path.has(e.to) && states.get(e.to)?.prerequisiteIds.includes(e.from))) {
          edges.add(edge.id);
        }
      }
    } else if (tool?.kind === 'select') {
      for (const id of tool.ids) blocks.add(id);
      for (const edge of activeEdges) if (blocks.has(edge.from) && blocks.has(edge.to)) edges.add(edge.id);
    } else if (hoveredEdge) {
      blocks.add(hoveredEdge.from);
      blocks.add(hoveredEdge.to);
      edges.add(hoveredEdge.id);
    } else if (focusId !== null) {
      blocks.add(focusId);
      for (const e of activeEdges) {
        if (e.from === focusId || e.to === focusId) {
          blocks.add(e.from);
          blocks.add(e.to);
          edges.add(e.id);
        }
      }
    }
    return { blocks, edges };
  }, [activeEdges, hoveredEdge, focusId, tool, folded, states, sourceBlocks]);

  function askSelection(action: 'ask' | 'compare' | 'practice') {
    if (tool?.kind !== 'select' || !tool.ids.length || !onAskBlocks) return;
    const names = tool.ids.map(id => adapted.blockById.get(id)!.shortTitle).join(locale === 'en' ? ', ' : '、');
    const prompt = action === 'compare' ? t('请比较「{0}」的异同，用一个例子说明如何区分它们。', { 0: names })
      : action === 'practice' ? t('请围绕「{0}」出一道综合练习，先让我作答，再讲解。', { 0: names })
      : t(tool.ids.length > 1 ? '请用一个例子讲清「{0}」之间的联系。' : '请用一个例子讲清「{0}」。', { 0: names });
    setTool(undefined);
    onAskBlocks(prompt);
  }

  const syncView = useCallback(() => {
    const el = viewportRef.current;
    if (!el) return;
    const { scrollLeft: left, scrollTop: top, clientWidth: w, clientHeight: h } = el;
    if (viewportKey && canFold && w && h && w === view.w && h === view.h) latestView.current = {
      left, top, zoom, centeredChapterId, openChapterIds: chapters.length ? openChapterIds : undefined,
    };
    setView(prev => prev.left === left && prev.top === top && prev.w === w && prev.h === h ? prev : { left, top, w, h });
  }, [viewportKey, canFold, view.w, view.h, zoom, centeredChapterId, chapters.length, openChapterIds]);
  useLayoutEffect(() => {
    syncView();
    const observer = new ResizeObserver(syncView);
    observer.observe(viewportRef.current!);
    return () => observer.disconnect();
  }, [syncView]);
  useLayoutEffect(() => {
    if (!zoomView || pendingZoom.current !== zoomView || !w || !h) return;
    viewportRef.current?.scrollTo({ left: zoomView.left, top: zoomView.top, behavior: 'instant' });
    pendingZoom.current = undefined;
    syncView();
  }, [zoomView, syncView, w, h]);
  useEffect(() => () => window.clearTimeout(flashTimer.current), []);
  useEffect(() => {
    if (returnedBlockId === undefined || !w || !h) return;
    const timer = window.setTimeout(() => setReturnedBlockId(undefined), 1800);
    return () => window.clearTimeout(timer);
  }, [returnedBlockId, w, h]);
  useLayoutEffect(() => {
    if (!returnFocus || positionedReturn.current === returnFocus || !w || !h) return;
    if (returnFocus.locate && adapted.blockById.has(returnFocus.blockId)) {
      positionedReturn.current = returnFocus;
      locateMention(returnFocus.blockId);
      return;
    }
    const viewport = viewportRef.current!;
    const box = displayGeometry.blockBoxes.get(returnFocus.blockId);
    if (!box) return;
    positionedReturn.current = returnFocus;
    const { scrollLeft: left, scrollTop: top } = viewport;
    if (box.x + box.w <= left || box.x >= left + w || box.y + box.h <= top || box.y >= top + h) {
      viewport.scrollTo({ left: box.x - (w - box.w) / 2, top: box.y - (h - box.h) / 2, behavior: 'instant' });
      syncView();
    }
    viewport.querySelector<HTMLButtonElement>(`[data-block-id="${returnFocus.blockId}"] .kb-toggle`)?.focus({ preventScroll: true });
  }, [returnFocus, displayGeometry, syncView, w, h, adapted.blockById]);

  const [panelOpen, setPanelOpen] = useState(sidePanelOpen);
  if (panelOpen !== sidePanelOpen) {
    setPanelOpen(sidePanelOpen);
    if (sidePanelOpen && anchorId != null && w && renderRelated) {
      const box = displayGeometry.blockBoxes.get(anchorId);
      const id = box && (box.x + box.w < view.left || box.x > view.left + w)
        ? [...displayGeometry.blockBoxes].find(([, b]) => b.x + b.w / 2 >= view.left && b.x < view.left + w)?.[0] : anchorId;
      setReading({ id: id ?? anchorId, zoom, width: w, left: view.left });
      setDraft(undefined);
    }
  }
  useLayoutEffect(() => {
    if (!reading || !w) return;
    const box = displayGeometry.blockBoxes.get(reading.id);
    if (box) viewportRef.current!.scrollLeft = split ? box.x + (box.w - w) / 2 : reading.left;
    if (!sidePanelOpen) {
      const frame = requestAnimationFrame(() => setReading(undefined));
      return () => cancelAnimationFrame(frame);
    }
  }, [displayGeometry.blockBoxes, reading, sidePanelOpen, split, w]);

  function zoomTo(requested: number, point?: { x: number; y: number }) {
    const viewport = viewportRef.current;
    const next = Math.max(minZoom, Math.min(1.6, requested));
    const previousZoom = pendingZoom.current?.zoom ?? zoom;
    if (!viewport || next === previousZoom) return;
    setReading(undefined);
    setCenteredChapterId(undefined);
    const { x, y } = point ?? { x: w / 2, y: h / 2 };
    const ratio = next / previousZoom;
    function anchoredOffset(scroll: number, pointer: number, viewportSize: number, mapSize: number, center = mapSize / 2) {
      const oldInset = Math.max(0, viewportSize / 2 - center * previousZoom);
      const newInset = Math.max(0, (viewportSize - mapSize * next) / 2);
      const offset = (scroll + pointer - oldInset) * ratio + newInset - pointer;
      return Math.max(0, Math.min(offset, mapSize * next - viewportSize));
    }
    pendingZoom.current = {
      zoom: next,
      left: anchoredOffset(pendingZoom.current?.left ?? viewport.scrollLeft, x, w, geometry.width, centerX),
      top: anchoredOffset(pendingZoom.current?.top ?? viewport.scrollTop, y, h, geometry.height),
    };
    setZoomView(pendingZoom.current);
  }
  const wheelZoom = useEffectEvent((event: WheelEvent) => {
    const viewport = viewportRef.current!;
    const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? h : 1);
    if (!event.ctrlKey && !event.metaKey) {
      if (showRelated && !event.deltaX && !event.shiftKey && viewport.scrollWidth > w && viewport.scrollHeight <= h &&
        !(event.target as Element).closest('.kb-related, .kb-draft')) {
        event.preventDefault();
        viewport.scrollLeft += delta;
      }
      return;
    }
    event.preventDefault();
    const rect = viewport.getBoundingClientRect();
    zoomTo((pendingZoom.current?.zoom ?? zoom) * Math.exp(-delta * .006),
      { x: event.clientX - rect.left, y: event.clientY - rect.top });
  });
  useEffect(() => {
    const viewport = viewportRef.current;
    if (!canvasControls || !viewport) return;
    const handleWheel = (event: WheelEvent) => wheelZoom(event);
    viewport.addEventListener('wheel', handleWheel, { passive: false });
    return () => viewport.removeEventListener('wheel', handleWheel);
  }, [canvasControls]);

  function focusCard(id: number) {
    viewportRef.current?.querySelector<HTMLButtonElement>(`[data-block-id="${id}"] .kb-toggle`)?.focus({ preventScroll: true });
  }
  function closePreview() {
    if (preview) focusCard(preview.id);
    setPopoverBlockId(null);
  }
  useEffect(() => {
    if (!draft && !tool && popoverBlockId === null) return;
    function handleEscape(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (draft) { setDraft(undefined); return; }
      if (tool) {
        if (dragRef.current.selecting) dragRef.current.active = false;
        setDragging(false);
        closeTool();
        return;
      }
      focusCard(popoverBlockId!);
      setPopoverBlockId(null);
    }
    window.addEventListener('keydown', handleEscape);
    return () => window.removeEventListener('keydown', handleEscape);
  }, [popoverBlockId, draft, tool]);

  function openFullscreen(id: number) {
    setPopoverBlockId(null);
    setHoveredBlockId(null);
    setHoveredEdge(null);
    hideTooltip();
    setFullscreenBlockId(id);
  }
  function closeFullscreen() {
    setFullscreenBlockId(null);
    if (fullscreen) requestAnimationFrame(() => focusCard(fullscreen.id));
  }
  const openBlockChat = onOpenBlockChat && ((id: number, block: AdaptedBlock) => {
    syncView();
    setPopoverBlockId(null);
    setFullscreenBlockId(null);
    setHoveredBlockId(null);
    setHoveredEdge(null);
    hideTooltip();
    onOpenBlockChat(id, block);
  });
  function study(id: number, atomId?: number | null) {
    if (onStudyBlock) {
      setPopoverBlockId(null);
      setFullscreenBlockId(null);
      setHoveredBlockId(null);
      onStudyBlock(id, atomId);
    } else {
      openFullscreen(id);
    }
  }
  const pendingJump = useRef<{ blockId?: number; previousX: number }>(undefined);
  const finishJump = useEffectEvent(() => {
    const target = pendingJump.current;
    if (!target) return;
    pendingJump.current = undefined;
    if (target.blockId !== undefined) return jumpToBlock(target.blockId, !!sourceTool);
    if (centerX === undefined) return;
    const viewport = viewportRef.current!;
    viewport.scrollLeft = target.previousX + mapX;
    viewport.scrollTo({
      left: mapX + centerX * zoom - w / 2,
      top: mapY + (geometry.height + rechargeInset) * zoom / 2 - h / 2,
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
    });
  });
  useLayoutEffect(() => { finishJump(); }, [openChapterIds]);
  const changeSource = useEffectEvent(() => {
    if (!graphSource) {
      if (sourceTool) closeTool();
      return;
    }
    setDraft(undefined);
    setTool({ kind: 'source', id: graphSource.id, title: graphSource.title, blockId: graphSource.blockId,
      before: sourceTool?.before ?? captureView(), overview: sourceTool ? sourceTool.overview : beforeOverview });
  });
  const readyToLocate = !!(showRelated && h);
  useLayoutEffect(() => {
    if (!readyToLocate) return;
    const frame = requestAnimationFrame(() => changeSource());
    return () => cancelAnimationFrame(frame);
  }, [readyToLocate, graphSource]);
  const locateSource = useEffectEvent((id: number) => {
    jumpToBlock(id, true);
    if (graphSource) graphSource.locate(sourceAnchors?.find(item => item.blockId === id) ?? { sourceId: graphSource.id, blockId: id });
  });
  useLayoutEffect(() => {
    if (readyToLocate && sourceTarget !== undefined) locateSource(sourceTarget);
  }, [readyToLocate, sourceTarget, sourceTool]);
  function jumpToBlock(id: number, keepSource = false) {
    if (!keepSource) setTool(undefined);
    if (cardMode) {
      setPopoverBlockId(null);
      onSelectBlock?.(id);
    }
    const chapter = folded.get(id);
    if (chapter) {
      toggleChapter(chapter.id, id);
      return;
    }
    const box = displayGeometry.blockBoxes.get(id)!;
    const viewport = viewportRef.current!;
    viewport.scrollTo({
      left: box.x - (viewport.clientWidth - box.w) / 2,
      top: box.y - (viewport.clientHeight - box.h) / 2,
      behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
    });
    setSearch('');
    setSearchOpen(false);
    setHoveredBlockId(null);
    setHoveredEdge(null);
    if (cardMode || adapted.blockById.get(id)?.materializationStatus !== 'ready') focusCard(id);
    else if (fullscreen) setFullscreenBlockId(id);
    else setPopoverBlockId(id);
    setReading(undefined);
    setRelatedId(id);
    setFlashBlockId(id);
    window.clearTimeout(flashTimer.current);
    flashTimer.current = window.setTimeout(() => setFlashBlockId(null), 1400);
  }
  function toggleChapter(id: number, blockId?: number) {
    if (tool?.kind === 'select') setTool(undefined);
    setBeforeOverview(undefined);
    const next = new Set(openChapterIds);
    if (!next.delete(id)) {
      next.add(id);
      pendingJump.current = { blockId, previousX: view.left - mapX };
    }
    setZoomView({ zoom, left: view.left, top: view.top });
    setCenteredChapterId(next.has(id) ? id : centeredChapterId === id ? undefined : centeredChapterId);
    setSelection(next);
    clearFocus(next.has(id) ? id : undefined);
  }
  function clearFocus(id?: number) {
    onSelectBlock?.(undefined);
    setReading(undefined);
    setRelatedId(id);
    setHoveredBlockId(null);
    setHoveredEdge(null);
    setFlashBlockId(null);
    setPopoverBlockId(null);
    hideTooltip();
  }
  function captureView(): CanvasSnapshot {
    const { scrollLeft: left, scrollTop: top } = viewportRef.current!;
    return { left, top, zoom, openChapterIds, centeredChapterId, relatedId, reading, draft };
  }
  function restoreView(snapshot: CanvasSnapshot) {
    pendingJump.current = undefined;
    clearFocus(snapshot.relatedId);
    setSelection(snapshot.openChapterIds);
    setCenteredChapterId(snapshot.centeredChapterId);
    setReading(sidePanelOpen ? snapshot.reading : undefined);
    setDraft(snapshot.draft);
    pendingZoom.current = snapshot;
    setZoomView(snapshot);
  }
  function closeTool() {
    setTool(undefined);
    if (sourceTool) {
      restoreView(sourceTool.before);
      setBeforeOverview(sourceTool.overview);
    }
  }
  function toggleOverview() {
    setTool(undefined);
    closeSearch();
    if (beforeOverview) {
      restoreView(beforeOverview);
      setBeforeOverview(undefined);
      return;
    }
    setBeforeOverview(captureView());
    clearFocus();
    setDraft(undefined);
    setCenteredChapterId(undefined);
    setSelection(new Set());
    setZoomView(undefined);
  }
  function resetView() {
    setTool(undefined);
    setBeforeOverview(undefined);
    setCenteredChapterId(undefined);
    const first = chapters[0]?.id;
    if (first !== undefined && !openChapterIds.has(first)) setSelection(new Set(openChapterIds).add(first));
    clearFocus(first ?? adapted.blocks[0]?.id);
    setSearch('');
    setFullscreenBlockId(null);
    viewportRef.current?.scrollTo({ left: 0, top: 0, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
  }

  type NotePoint = { key: string; x: number; y: number; guide: string; target?: number; copy?: boolean };
  const [moving, setMoving] = useState<NotePoint>();
  function noteBounds(block: BoxRect) {
    return {
      x: (geometry.width - block.w) / 2 - block.x, y: geometry.height / 2 - block.y,
      w: (Math.max(geometry.width, w / zoom) - block.w) / 2, h: geometry.height / 2 + mapY / zoom - 76,
    };
  }
  function portHandle(key: string, id: number, [x, y]: [number, number]) {
    return <circle className="kb-wire-port" cx={x} cy={y} r={4.5 / zoom} data-port-id={id}
      data-wire-key={key} data-moving={movingPort?.key === key || undefined} />;
  }
  type NoteLayout = Record<string, { x: number; y: number }>;
  const [automatic, setAutomatic] = useState<NoteLayout>({});
  const origins: NoteLayout = {};
  const arrangeNotes = useEffectEvent(() => {
    const viewport = viewportRef.current!;
    const next: NoteLayout = {};
    const notes = Array.from(viewport.querySelectorAll<HTMLElement>('.kb-related > div'));
    const fixed = Array.from(viewport.querySelectorAll('.kb-card, .kb-card-summary, .kb-chapter, .kb-level'));
    const placed: BoxRect[] = [];
    const expanded = notes.filter(item => {
      if (item.offsetWidth && !item.querySelector('.kb-related-marker')) return true;
      fixed.push(item);
      return false;
    });
    expanded.sort((a, b) => Number(!!positions[noteKey(b)]) - Number(!!positions[noteKey(a)]));
    for (const item of expanded) {
      const group = item.parentElement!;
      const key = noteKey(item);
      const origin = origins[key];
      const block = geometry.blockBoxes.get(Number(group.dataset.noteId))!;
      const measure = measureFrom(group, zoom);
      const box = { ...measure(item), ...origin };
      const peers = fixed.map(measure).filter(p => p.w && p.h);
      const cx = block.x + block.w / 2;
      for (const p of placed) peers.push({ ...p, x: p.x - cx, y: p.y - block.y });
      const free = clearNote(box, peers, noteBounds(block));
      // Keep the pointer over a card opened from a compact marker.
      if (free && (!compact || (Math.abs(free.x - box.x) < box.w / 2 && Math.abs(free.y - box.y) < box.h / 2))) {
        next[key] = free;
      }
      const point = next[key] ?? origin;
      placed.push({ ...box, x: point.x + cx, y: point.y + block.y });
    }
    if (Object.keys(next).length !== Object.keys(automatic).length ||
      Object.entries(next).some(([key, p]) => p.x !== automatic[key]?.x || p.y !== automatic[key]?.y)) setAutomatic(next);
  });
  useLayoutEffect(() => {
    if (!showRelated || mainOnly) return;
    const observer = new ResizeObserver(() => arrangeNotes());
    viewportRef.current!.querySelectorAll('.kb-related > div').forEach(item => observer.observe(item));
    return () => observer.disconnect();
  }, [showRelated, mainOnly, questionsOnly, questions, geometry, zoom, positions, activeNoteId]);
  const related = showRelated && !mainOnly && layout.columns.flatMap((column, col) => column.blocks.map((block, row) => {
    const id = block.id;
    if (folded.has(id)) return null;
    const source = linked(id);
    const allQuestions = questions[id] ?? [];
    const pending = questionsOnly ? allQuestions.filter(q => !q.understood) : allQuestions;
    if (questionsOnly && !pending.length) return null;
    const active = activeNoteId === id;
    if (block.materializationStatus !== 'ready' || !(active || source || pins[id]?.length || pending.length || block.hasSourceAlignment || hasRelated?.(id))) return null;
    const box = geometry.blockBoxes.get(id)!;
    const half = box.w / 2;
    const last = column.blocks.length - 1;
    const bottom = geometry.blockBoxes.get(column.blocks[last].id)!;
    const topY = Math.max(80 - mapY / zoom, Math.min(box.y - 158, geometry.layerHeaderBoxes[col].y - 96));
    const bottomY = Math.min(geometry.height + mapY / zoom - 72, bottom.y + bottom.h + 150);
    const offset = last ? (row / last - .5) * (box.w - 68) : -56;
    function position(key: string, x: number, y: number) {
      const point = moving?.key === key ? moving : positions[key];
      const bounds = noteBounds(box);
      origins[key] = point ? {
        x: Math.max(bounds.x - bounds.w, Math.min(point.x, bounds.x + bounds.w)),
        y: Math.max(bounds.y - bounds.h, Math.min(point.y, bounds.y + bounds.h)),
      } : { x, y };
      return moving?.key === key ? origins[key] : automatic[key] ?? origins[key];
    }
    const clampX = (x: number) => Math.max(12 - box.x, Math.min(x, geometry.width - box.x - box.w - 12));
    const { x: upper, y: up } = position(id + ':top', clampX(offset), topY - box.y);
    const { x: lower, y: down } = position(id + ':bottom', clampX(-offset), bottomY - box.y);
    function branch(note: string, x: number, y: number, crossesRow: boolean) {
      const key = 'wire:' + note;
      const auto = noteBranch(localBox, x, y, summaryHeight, !!automatic[note]);
      if (!auto) return <g />;
      let { px, py, d } = auto;
      const pin = wirePoint(key);
      const detour = crossesRow && Math.abs(x) <= half && (y <= -box.h || y >= box.h * 2);
      const dir = x < 0 ? -1 : 1;
      const lane = dir * (half + 18);
      if (pin) {
        px = pin.x * box.w - half;
        py = pin.y * box.h;
        if (!detour && ((py === 0 && y < 0) || (py === box.h && y > box.h && !summaryHeight))) {
          const mid = (py + y) / 2;
          d = `M${px} ${py} C${px} ${mid} ${x} ${mid} ${x} ${y}`;
        } else {
          d = roundedOrthoPath([...toGutter(localBox, [px, py], lane), [lane, y], [x, y]]);
        }
      } else if (detour) {
        px = dir * half;
        py = box.h / 2 + edgeOffset(box.h, y - box.h / 2, Math.abs(x));
        const bend = y < 0 ? -24 : 24;
        d = `M${px} ${py} Q${lane} ${py} ${lane} ${py + bend} V${y - 3 * bend} Q${lane} ${y} ${x} ${y}`;
      }
      const bendKey = key + ':bend';
      d = bendWire(d, wirePoint(bendKey));
      return <g className="edge-group">
        <path d={d} />
        {!draft && <><path className="wire-hit" data-wire-key={bendKey} d={d} />{portHandle(key, id, [px, py])}</>}
      </g>;
    }
    const summaryHeight = block.narrativeSummary && !compact ? SUMMARY_HEIGHT : 0;
    const localBox = { x: -half, y: 0, w: box.w, h: box.h };
    return <div className="kb-related" key={id} data-note-id={id} data-active={active || undefined}
      data-moving={moving?.key.startsWith(id + ':') || undefined}
      data-remount={moving?.target !== undefined && moving.key.startsWith(id + ':') ? moving.copy ? 'copy' : 'move' : undefined}
      data-source-match={sourceFocus ? highlights(id) : undefined}
      role="group" aria-label={t('旁注卡')}
      style={{ left: box.x, top: box.y, width: box.w, height: box.h, '--upper': half + upper + 'px',
        '--lower': half + lower + 'px', '--up': up + 'px', '--down': down + 'px' } as CSSProperties}>
      <svg aria-hidden="true" className="kb-branches">
        {branch(`${id}:top`, upper, up, row > 0)}
        {branch(`${id}:bottom`, lower, down, row < last)}
      </svg>
      {moving?.guide && moving.key.startsWith(id + ':') && <svg aria-hidden="true" className="kb-branches kb-guides">
        <path d={moving.guide} />
      </svg>}
      {renderRelated(id, {
        active, compact, linked: source, sourceMoved: sourceMoved(id), onUnlink: () => link(id), onSourceHover: setHoverSource,
        onActivate: () => {
          setPopoverBlockId(null);
          onSelectBlock?.(id);
          setRelatedId(id);
          if (reading) setReading({ ...reading, id });
        },
        linking: !!draft?.fromCard && active,
        onLinkMore: item => {
          setRelatedId(id);
          setDraft(draft?.fromCard ? undefined : {
            x: (box.x + half + upper) * zoom + mapX, y: (box.y + up) * zoom + mapY, fromCard: true,
            item: { kind: 'source', id: item.id, title: item.title },
          });
        },
        questionsOnly, pins: questionsOnly ? [] : pins[id] ?? [], onUnpin: pin => removePin(id, pin),
        questions: pending, reviewIndex: review?.block.id === id ? review.index : undefined,
        onToggleQuestion: question => toggleQuestion(id, question),
      })}
    </div>;
  }));

  const dragRef = useRef({ active: false, moved: false, selecting: false, x: 0, y: 0, left: 0, top: 0,
    port: undefined as SVGElement | undefined, note: undefined as NoteDrag | undefined });
  function portPoint(event: ReactPointerEvent<HTMLDivElement>, port: SVGElement) {
    const key = port.dataset.wireKey!;
    if (!port.dataset.portId) {
      const { x, y } = dragRef.current;
      return { key, x: (positions[key]?.x ?? 0) + (event.clientX - x) / zoom,
        y: (positions[key]?.y ?? 0) + (event.clientY - y) / zoom };
    }
    const el = event.currentTarget;
    const rect = el.getBoundingClientRect();
    const box = displayGeometry.blockBoxes.get(Number(port.dataset.portId))!;
    const dx = event.clientX - rect.left + el.scrollLeft - box.x;
    const dy = event.clientY - rect.top + el.scrollTop - box.y;
    const inset = 10 * zoom;
    const along = (v: number, size: number) => Math.max(inset, Math.min(size - inset, v)) / size;
    const onSide = Math.min(dx, box.w - dx) < Math.min(dy, box.h - dy);
    return {
      key,
      x: onSide ? Number(dx > box.w / 2) : along(dx, box.w),
      y: onSide ? along(dy, box.h) : Number(dy > box.h / 2),
    };
  }
  function draggedAttachment(from: number, element: HTMLElement): GraphAttachment | undefined {
    const { projectSource, pinIndex, questionIndex } = element.dataset;
    if (projectSource) return { kind: 'source', id: projectSource, title: '' };
    if (pinIndex !== undefined) {
      const pin = pins[from][Number(pinIndex)];
      return { kind: 'pin', title: pin.text, pin };
    }
    if (questionIndex !== undefined) {
      const list = questions[from];
      const q = (questionsOnly ? list.filter(q => !q.understood) : list)[Number(questionIndex)];
      return { kind: 'question', title: q.text, understood: q.understood };
    }
  }
  function noteTarget(event: ReactPointerEvent<HTMLDivElement>, note: NoteDrag) {
    if (!note.item) return;
    const rect = event.currentTarget.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) return;
    const x = event.clientX - rect.left + event.currentTarget.scrollLeft;
    const y = event.clientY - rect.top + event.currentTarget.scrollTop;
    for (const [id, box] of displayGeometry.blockBoxes) {
      if (x < box.x || x > box.x + box.w || y < box.y || y > box.y + box.h) continue;
      if (id === note.from || folded.has(id) || adapted.blockById.get(id)?.materializationStatus !== 'ready') return;
      if (note.item.kind === 'source' && linked(id) && linked(id)?.id !== note.item.id) return;
      return id;
    }
  }
  function notePoint(event: ReactPointerEvent, note: NoteDrag) {
    const block = geometry.blockBoxes.get(Number(note.element.parentElement!.dataset.noteId))!;
    return placeNote(note, (event.clientX - dragRef.current.x) / zoom, (event.clientY - dragRef.current.y) / zoom,
      zoom, event.type === 'pointerup', noteBounds(block));
  }
  const [dragging, setDragging] = useState(false);
  function attachNote(id: number, item = draft?.item, from?: number) {
    if (!item) return;
    if (item.kind === 'pin') {
      addPin(id, item.pin);
      if (from !== undefined) removePin(from, item.pin);
    } else if (item.kind === 'question') {
      const question = { text: item.title, understood: item.understood };
      if (questionsOnly) setReviewQuestion(question);
      saveQuestions(id, [question, ...(questions[id] ?? []).filter(q => q.text !== item.title)], from);
    } else link(id, item.id, from);
    setDraft(undefined);
    if (!questionsOnly || item.kind !== 'question') setNoteFilter('all');
    if (sourceTool && item.kind === 'pin' && item.pin.source?.sourceId === sourceTool.id) {
      setTool({ ...sourceTool, blockId: id });
      return;
    }
    jumpToBlock(id);
    if (split) setReading({ ...reading, id });
  }
  const handleSidebarDrag = useEffectEvent((event: PointerEvent, panel: HTMLElement) =>
    startGraphDrag(event, panel, conversationId, item => { if (item) setDraft(undefined); }, (item, target, e) => {
      const viewport = viewportRef.current;
      if (!viewport?.contains(target)) return;
      if (target.dataset.blockId) attachNote(Number(target.dataset.blockId), item);
      else {
        const rect = viewport.getBoundingClientRect();
        setDraft({ item, x: viewport.scrollLeft + Math.max(130, Math.min(e.clientX - rect.left, w - 130)),
          y: viewport.scrollTop + Math.max(44, Math.min(e.clientY - rect.top, h - 44)) });
      }
    }));
  const canDrop = !!showRelated && !!sidePanelOpen;
  useEffect(() => {
    const panel = document.getElementById('um-right-panel');
    if (!panel || !canDrop) return;
    let cancel: (() => void) | undefined;
    const start = (e: PointerEvent) => { cancel?.(); cancel = handleSidebarDrag(e, panel); };
    panel.addEventListener('pointerdown', start);
    return () => { panel.removeEventListener('pointerdown', start); cancel?.(); };
  }, [canDrop, tree.id]);
  const canvasItems = '.kb-card, .kb-chapter, .kb-level, .edge-group, .kb-related, .kb-draft';
  function selectArea(event: ReactPointerEvent<HTMLDivElement>) {
    const drag = dragRef.current;
    const rect = event.currentTarget.getBoundingClientRect();
    const x = Math.min(event.clientX, drag.x) - rect.left + drag.left;
    const y = Math.min(event.clientY, drag.y) - rect.top + drag.top;
    const box = { x, y, w: Math.abs(event.clientX - drag.x), h: Math.abs(event.clientY - drag.y) };
    const ids: number[] = [];
    for (const [id, card] of displayGeometry.blockBoxes) {
      if (folded.has(id) || adapted.blockById.get(id)?.materializationStatus !== 'ready') continue;
      if (card.x < x + box.w && card.x + card.w > x && card.y < y + box.h && card.y + card.h > y) ids.push(id);
    }
    setTool({ kind: 'select', ids, box: event.type === 'pointerup' ? undefined : box });
  }
  function finishDrag(event: ReactPointerEvent<HTMLDivElement>) {
    const drag = dragRef.current;
    if (!drag.active || (event.type === 'lostpointercapture' && drag.note && event.target !== drag.note.element)) return;
    if (drag.selecting && drag.moved) {
      if (event.type === 'pointerup') selectArea(event);
      else setTool(undefined);
    }
    if ((drag.note || drag.port) && drag.moved && event.type === 'pointerup') {
      const target = drag.note && noteTarget(event, drag.note);
      if (drag.note && target !== undefined) attachNote(target, drag.note.item, event.altKey ? undefined : drag.note.from);
      else {
        const { key, x, y } = drag.port ? portPoint(event, drag.port) : notePoint(event, drag.note!);
        savePosition(key, { x, y });
        event.currentTarget.focus({ preventScroll: true });
      }
    }
    drag.active = false;
    drag.selecting = false;
    drag.note = undefined;
    drag.port = undefined;
    setMovingPort(undefined);
    setMoving(undefined);
    setDragging(false);
  }

  return (
    <div className="kb-workspace" data-streaming-graph={streamingGraph || undefined}>
      <header className="kb-header">
        {headerLeftSlot && <div className="kb-brand">{headerLeftSlot}</div>}
        <div className="kb-find-bar" data-compact={canvasControls || undefined} data-expanded={searchOpen || undefined}
          onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) closeSearch(); }}>
          {canvasControls && <button ref={searchTrigger} type="button" className="kb-icon-btn"
            aria-label={t('查找知识块或知识点')} title={t('查找知识块或知识点')} aria-expanded={searchOpen}
            aria-controls={searchOpen ? `${uid}-search` : undefined} onClick={() => {
              if (searchOpen) closeSearch();
              else setSearchOpen(true);
            }}><MagnifyingGlass size={17} /></button>}
          {(!canvasControls || searchOpen) && <form id={`${uid}-search`} className="kb-find-field" onSubmit={event => {
            event.preventDefault();
            if (searchResults.length) jumpToBlock(searchResults[0].id);
          }}>
            {!canvasControls && <MagnifyingGlass size={16} aria-hidden="true" />}
            <input ref={searchInput} autoFocus={canvasControls} aria-label={t('查找知识块或知识点')} placeholder={t('查找知识块或知识点')} value={search}
              onChange={event => setSearch(event.target.value)}
              onKeyDown={event => {
                if (clearSearchOnEscape(event, search, () => setSearch(''))) return;
                if (event.key === 'Escape') { closeSearch(); searchTrigger.current?.focus(); event.stopPropagation(); }
              }} />
            <SearchClear value={search} onClear={() => setSearch('')} input={searchInput} />
          </form>}
          {searchTerm && <div className="kb-find-results" aria-label={t('搜索结果')}>
            <p role="status">{searchResults.length ? t('找到 {0} 个知识块', { 0: searchResults.length }) : t('没有找到匹配的知识块')}</p>
            {searchResults.map(block => <button type="button" key={block.id} onClick={() => jumpToBlock(block.id)}>
              <span>{block.shortTitle}</span><small>{block.domainTitle}</small>
            </button>)}
          </div>}
        </div>
        <div className="kb-header-tools">
          {!!chapters.length && <button type="button" className="kb-icon-btn kb-side-note-toggle"
            title={t(beforeOverview ? '返回原视图' : '章节总览')} aria-label={t('章节总览')} aria-pressed={!!beforeOverview} onClick={toggleOverview}>
            <SquaresFour size={17} /><span>{t('章节总览')}</span>
          </button>}
          {showRelated && <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button type="button" className="kb-icon-btn" aria-label={t('图谱着色')} title={t('图谱着色')} aria-pressed={colorMode !== 'default'}>
                <Palette size={18} />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="um-native-menu">
              <DropdownMenuRadioGroup value={colorMode} onValueChange={setColorMode}>
                <DropdownMenuRadioItem value="default">{t('默认')}</DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="progress">{t('学习进度')}</DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="weakness">{t('薄弱程度')}</DropdownMenuRadioItem>
              </DropdownMenuRadioGroup>
              {colorMode !== 'default' && <>
                <DropdownMenuSeparator />
                <div className="grid grid-cols-2 gap-2 px-2 py-1 text-xs text-muted-foreground">
                  {(colorMode === 'progress' ? ['done', 'started'] as const : ['weak', 'due', 'doubt', 'passed'] as const).map(key =>
                    <span key={key} className="flex items-center gap-1.5">
                      <i className="size-2 rounded-full" style={{ background: tones[key][1] }} />{t(tones[key][0])}
                    </span>)}
                </div>
              </>}
            </DropdownMenuContent>
          </DropdownMenu>}
          {showRelated && <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button type="button" className="kb-icon-btn kb-side-note-toggle" aria-pressed={!mainOnly}
                title={t('旁注卡')} aria-label={t('旁注卡')}>
                {questionsOnly ? <ChatCircleDots size={17} /> : <Stack size={17} />}
                <span>{questionsOnly ? t('未解决的疑问（{0}）', { 0: unresolved.length }) : t('旁注卡')}</span>
                <CaretDown size={12} />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="um-native-menu">
              <DropdownMenuRadioGroup value={noteFilter} onValueChange={value => {
                setDraft(undefined);
                if (value === 'questions') reviewAt(0);
                else setNoteFilter(value);
              }}>
                <DropdownMenuRadioItem value="all">{t('全部旁注卡')}</DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="questions" disabled={!unresolved.length}>
                  {t('未解决的疑问（{0}）', { 0: unresolved.length })}
                </DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="hidden">{t('隐藏旁注卡')}</DropdownMenuRadioItem>
              </DropdownMenuRadioGroup>
              {!!unresolved.length && <>
                <DropdownMenuSeparator />
                <div className="max-h-[40vh] w-64 overflow-y-auto">
                  {unresolved.map(({ block, question }, i) => <DropdownMenuItem key={block.id + ':' + question.text}
                    onSelect={() => reviewAt(i)}>
                    <div className="min-w-0">
                      <div className="truncate text-xs text-muted-foreground">{block.shortTitle}</div>
                      <div className="line-clamp-2" title={question.text}>{question.text}</div>
                    </div>
                  </DropdownMenuItem>)}
                </div>
              </>}
            </DropdownMenuContent>
          </DropdownMenu>}
          <button type="button" className="kb-icon-btn" onClick={resetView} aria-label={t('回到起点')} title={t('回到起点')}><Compass size={18} /></button>
          {headerRightSlot}
        </div>
      </header>
      <div className="kb-canvas-shell">
        <ContextMenu>
        <ContextMenuTrigger asChild disabled={!showRelated || !!draft}>
        <div ref={viewportRef} className={`kb-viewport${dragging ? ' dragging' : ''}`} onScroll={syncView}
          tabIndex={0} role="region" aria-label={t('知识结构画布')} data-linking={!!draft?.item || undefined}
          data-picking={picking || undefined}
          onContextMenuCapture={event => {
            const block = (event.target as Element).closest<HTMLElement>('.kb-card[data-block-id]');
            const id = block ? Number(block.dataset.blockId) : undefined;
            setMenuBlock(id);
            setChats(id === undefined ? [] : relatedChats?.(id, pins[id] ?? []) ?? []);
          }}
          onKeyDown={event => {
            if (event.target !== event.currentTarget || dragging || draft || event.defaultPrevented) return;
            if (!(event.metaKey || event.ctrlKey) || event.altKey || event.key.toLowerCase() !== 'z') return;
            if (restoreMove(event.shiftKey ? 'redo' : 'undo')) event.preventDefault();
          }}
          onPointerDown={event => {
            if (event.button !== 0 || !event.isPrimary) return;
            const el = event.currentTarget;
            const target = event.target as Element;
            const port = target.closest<SVGElement>('[data-wire-key]') ?? undefined;
            if (port) hideTooltip();
            const element = !draft && target.closest<HTMLElement>('.kb-related-top, .kb-related-bottom');
            let note;
            if (element) {
              const measure = measureFrom(element.parentElement!, zoom);
              const peers = Array.from(el.querySelectorAll('.kb-card, .kb-related > div'))
                .filter(item => item !== element).map(measure).filter(item => item.w && item.h);
              const from = Number(element.parentElement!.dataset.noteId);
              note = { element, key: noteKey(element), box: measure(element), peers, from, item: draggedAttachment(from, element) };
            }
            dragRef.current = {
              active: !!port || !!note || (event.pointerType === 'mouse' && !target.closest('button.kb-retention-badge, .kb-related, .kb-draft')),
              selecting: !!onAskBlocks && !!showRelated && !draft && (event.shiftKey || picking) && !target.closest(canvasItems),
              note, port, moved: false, x: event.clientX, y: event.clientY,
              left: el.scrollLeft, top: el.scrollTop,
            };
          }}
          onPointerMove={event => {
            if (draft?.item && wire.current) {
              const rect = event.currentTarget.getBoundingClientRect();
              const id = (event.target as Element).closest<HTMLElement>('.kb-card')?.dataset.blockId;
              const target = displayGeometry.blockBoxes.get(Number(id));
              const summaryHeight = !compact && adapted.blockById.get(Number(id))?.narrativeSummary ? SUMMARY_HEIGHT * zoom : 0;
              const x = event.clientX - rect.left + event.currentTarget.scrollLeft;
              const y = event.clientY - rect.top + event.currentTarget.scrollTop;
              const mid = (draft.y + y) / 2;
              wire.current.setAttribute('d', target ? noteBranch(target, draft.x, draft.y, summaryHeight)?.d ?? ''
                : `M${draft.x} ${draft.y} C${draft.x} ${mid} ${x} ${mid} ${x} ${y}`);
            }
            const drag = dragRef.current;
            if (!drag.active || event.buttons !== 1) return;
            const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
            if (!drag.moved) {
              if (Math.hypot(dx, dy) < 5) return;
              drag.moved = true;
              (drag.note?.element ?? event.currentTarget).setPointerCapture(event.pointerId);
              setDragging(true);
              setHoveredBlockId(null);
              setHoveredEdge(null);
              hideTooltip();
            }
            if (drag.selecting) selectArea(event);
            else if (drag.port) setMovingPort(portPoint(event, drag.port));
            else if (drag.note) setMoving({ ...notePoint(event, drag.note), target: noteTarget(event, drag.note), copy: event.altKey });
            else event.currentTarget.scrollTo(drag.left - dx, drag.top - dy);
          }}
          onPointerUp={finishDrag} onPointerCancel={finishDrag} onLostPointerCapture={finishDrag}
          onClickCapture={event => {
            if (dragRef.current.moved && event.detail > 0) { event.stopPropagation(); event.preventDefault(); return; }
            const block = (event.target as Element).closest<HTMLElement>('.kb-card[data-block-id]');
            if (draft?.item && block) {
              event.stopPropagation();
              event.preventDefault();
              attachNote(Number(block.dataset.blockId));
            }
          }}
          onClick={event => {
            if ((event.target as Element).closest(canvasItems)) return;
            setPopoverBlockId(null);
            onSelectBlock?.(undefined);
            setDraft(undefined);
            closeTool();
          }}
          onDoubleClick={event => {
            if (!showRelated || dragRef.current.moved) return;
            const target = event.target as Element;
            if (target.matches('[data-wire-key]')) {
              const parts = target.parentElement!.querySelectorAll<SVGElement>('[data-wire-key]');
              resetWire(Array.from(parts, part => part.dataset.wireKey!));
              event.currentTarget.focus({ preventScroll: true });
              hideTooltip();
              return;
            }
            if (target.closest(canvasItems)) return;
            const rect = event.currentTarget.getBoundingClientRect();
            const x = Math.max(130, Math.min(event.clientX - rect.left, w - 130));
            const y = Math.max(44, Math.min(event.clientY - rect.top, h - 44));
            setDraft({ x: view.left + x, y: view.top + y });
          }}>
          <div className="kb-pan-surface" style={{ width: displayGeometry.width, height: displayGeometry.height }}
            onContextMenu={event => {
              const target = event.target as Element;
              if (target.closest(canvasItems) && !target.closest('.kb-card')) event.stopPropagation();
            }}
            onFocus={event => {
              const id = (event.target as HTMLElement).closest<HTMLElement>('[data-block-id]')?.dataset.blockId;
              if (id && !draft) setRelatedId(Number(id));
            }}>
          {tool?.kind === 'select' && tool.box && <div className="kb-marquee" style={{
            left: tool.box.x, top: tool.box.y, width: tool.box.w, height: tool.box.h,
          }} />}
          {draft?.item && <svg className="kb-branches kb-link-wire"
            aria-hidden="true"><path ref={wire} /></svg>}
          {draft && !draft.fromCard && <div className="kb-draft" data-pending={!!draft.item || undefined}
            style={{ left: draft.x, top: draft.y - (draft.item ? 38 : Math.min(200, Math.max(0, draft.y - view.top + 214 - h))) }}>
            {draft.item ? <>
              <strong>{draft.item.kind === 'question' ? <ChatCircleDots /> : draft.item.kind === 'source' ? <FileText /> : draft.item.pin.source ? <FileText /> : draft.item.pin.noteId ? <NotePencil /> : <PushPin />}<span>{draft.item.title}</span></strong>
              <small>{t('点击知识块关联')}</small>
            </> : <GraphNotePicker key={draft.question} initialQuestion={draft.question} sources={sources} onPick={item => setDraft({ ...draft, item })}
              onClose={() => setDraft(undefined)} />}
            <button className="kb-unpin" type="button" aria-label={t('取消')} onClick={() => setDraft(undefined)}><X /></button>
          </div>}
          <div className="kb-map" data-color-mode={showRelated ? colorMode : undefined} data-overview={overview || undefined} data-source-focus={!!sourceFocus || undefined}
            data-edge-focus={!!hoveredEdge || !!tool || undefined} data-compact={(showRelated && compact) || undefined}
            data-tracing={tool?.kind === 'trace' || !!sourceTool || undefined} style={{ width: geometry.width, height: geometry.height, left: mapX, top: mapY,
            transform: zoom === 1 ? undefined : `scale(${zoom})` }}>
            <svg className="kb-wires" width={geometry.width} height={geometry.height} aria-hidden="true">
              <defs>
                {Object.entries({ default: '--kb-wire', ready: '--kb-wire-ready', active: '--kb-accent', fresh: '--kb-wire-fresh', fading: '--kb-wire-fading' }).map(([name, color]) => <marker key={name} id={`${uid}-${name}`} viewBox="0 0 10 10"
                  refX="9" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
                  <path d="M1 1 9 5 1 9Z" fill={`var(${color})`} />
                </marker>)}
              </defs>
              {routes.map(({ edge, d, start, end, bridges }) => {
                const active = focus.edges.has(edge.id);
                const span = Math.abs(geometry.columnIndexByBlockId.get(edge.from)! - geometry.columnIndexByBlockId.get(edge.to)!);
                const cls = active ? 'active' : focus.blocks.size && (tool || !reading || hoveredBlockId !== null || hoveredEdge) ? 'dimmed' : span <= 1 ? '' : 'quiet';
                const from = folded.has(edge.from) ? undefined : blockRetention?.[edge.from]?.state;
                const to = folded.has(edge.to) ? undefined : blockRetention?.[edge.to]?.state;
                const decaying = from === 'fading' || from === 'rusty' || to === 'fading' || to === 'rusty';
                const memoryState = decaying ? 'fading' : from === 'fresh' && to === 'fresh' ? 'fresh' : undefined;
                const bi = edge.kind === 'bidirectional';
                const association = bi && span === 0;
                const fog = adapted.blockById.get(edge.from)?.materializationStatus !== 'ready' ||
                  adapted.blockById.get(edge.to)?.materializationStatus !== 'ready';
                const readyWire = streamingGraph && !fog;
                const reveal = !fog && (materializing.has(edge.from) || materializing.has(edge.to));
                const maskId = `${uid}-wire-${edge.id}`;
                const marker = association ? undefined : `url(#${uid}-${active ? 'active' : (fog ? undefined : memoryState) ?? (readyWire ? 'ready' : 'default')})`;
                const fogMarker = association ? undefined : `url(#${uid}-${active ? 'active' : 'default'})`;
                const members = edge.members ?? [edge];
                const recommended = showingNext &&
                  members.some(item => item.from === returnedBlockId && item.to === suggestedNextId);
                const link = (e: AdaptedEdge) => `${adapted.blockById.get(e.from)!.shortTitle} ${bi ? '↔' : '→'} ${adapted.blockById.get(e.to)!.shortTitle}`;
                const title = members.length === 1 ? link(members[0]) : `${edge.fromCode} ${bi ? '↔' : '→'} ${edge.toCode}`;
                const body = members.length === 1 ? edge.rationale || t(bi ? '知识关联' : '前置知识')
                  : members.map(link).join('\n');
                return <g className="edge-group" key={edge.id} data-association={association || undefined}
                  data-secondary={!active && (bi || span > 1) || undefined}
                  onMouseEnter={() => setHoveredEdge(edge)}
                  onMouseMove={event => {
                    if (dragging || (event.target as Element).hasAttribute('data-port-id')) return hideTooltip();
                    const offset = event.currentTarget.ownerSVGElement!.getBoundingClientRect().top;
                    const a = geometry.blockBoxes.get(edge.from)!, b = geometry.blockBoxes.get(edge.to)!;
                    showTooltip(event, title, body, {
                      top: offset + Math.min(a.y, b.y) * zoom,
                      bottom: offset + Math.max(a.y + a.h, b.y + b.h) * zoom,
                    });
                  }}
                  onMouseLeave={() => { setHoveredEdge(null); hideTooltip(); }}>
                  {reveal && <mask id={maskId} maskUnits="userSpaceOnUse" x={0} y={0} width={geometry.width} height={geometry.height}>
                    <path className="kb-wire-materialize-mask" d={d} pathLength={1} />
                  </mask>}
                  {bridges && <path d={bridges} fill="none" stroke="var(--kb-bg)" strokeWidth={5} />}
                  {(streamingGraph || fog || reveal) && <path className={`wire-main materialization-fog ${cls}`}
                    data-retiring={reveal || undefined} data-hidden={!fog && !reveal || undefined} d={d}
                    markerEnd={fogMarker} markerStart={bi ? fogMarker : undefined} />}
                  <path className={`wire-main ${cls}`} data-hidden={fog || undefined} data-materialized={readyWire || undefined}
                    data-retention-state={active ? undefined : memoryState} d={d} mask={reveal ? `url(#${maskId})` : undefined}
                    markerEnd={marker} markerStart={bi ? marker : undefined} />
                  {recommended && <path className="kb-next-wire" d={d} pathLength={1} markerEnd={`url(#${uid}-active)`} />}
                  <path className="wire-hit" data-wire-key={showRelated && !draft ? portKey(edge, 'bend') : undefined} d={d} />
                  {showRelated && !draft && <>{portHandle(portKey(edge, edge.from), edge.from, start)}{portHandle(portKey(edge, edge.to), edge.to, end)}</>}
                </g>;
              })}
            </svg>
            {related}
            {layout.columns.map((col, index) => {
              const label = geometry.layerHeaderBoxes[index];
              if (chapters.length) {
                const openChapter = chapters.find(c => c.columns[0] === col);
                if (!openChapter) return null;
                const last = geometry.layerHeaderBoxes[index + openChapter.columns.length - 1];
                return <button key={col.layer} className="kb-chapter" aria-expanded="true"
                  aria-label={t('收起章节：{0}', { 0: openChapter.title })} onClick={() => toggleChapter(openChapter.id)}
                  style={{ left: label.x, top: label.y - 8, width: last.x + last.w - label.x }}>
                  <span>{openChapter.title}</span><CaretDown size={14} />
                </button>;
              }
              const names = col.blocks.map(block => stageTitleByBlock?.get(block.id) || (block.domainId != null && block.domainTitle));
              const title = !cardMode ? t('第 {0} 层', { 0: col.layer })
                : names[0] && names.every(name => name === names[0]) ? names[0]
                : index === 0 ? t('理解基础')
                : !building && index === layout.columns.length - 1 ? t('综合应用') : t('深入学习');
              return <div key={col.layer} className="kb-level" title={title}
                style={{ left: label.x, top: label.y, width: label.w, height: label.h }}>
                {title}
              </div>;
            })}
            {layout.columns.flatMap(col => col.blocks.map(block => {
              const chapter = folded.get(block.id);
              const box = geometry.blockBoxes.get(block.id)!;
              if (chapter) {
                const blocks = chapter.columns.flatMap(c => c.blocks);
                const completed = blocks.filter(b => states.get(b.id)?.status === 'completed').length;
                const progress = t('已完成 {0} / {1} 个知识块', { 0: completed, 1: blocks.length });
                return <button key={block.id} className={`kb-chapter${focus.blocks.has(block.id) ? ' highlighted' : ''}`} aria-expanded="false"
                  onMouseEnter={() => setHoveredBlockId(block.id)} onMouseLeave={() => setHoveredBlockId(null)}
                  title={`${chapter.title} · ${progress}`} aria-description={progress}
                  aria-label={t('展开章节：{0}', { 0: chapter.title })} onClick={() => toggleChapter(chapter.id)}
                  style={{ left: box.x, top: box.y, width: box.w, height: box.h }}>
                  <span className="kb-card-heading"><strong>{chapter.title}</strong><CaretRight size={15} /></span>
                  <small>{t('{0} 个知识块', { 0: blocks.length })}</small>
                  <Progress value={completed} max={blocks.length} className="h-[3px] bg-border" aria-hidden />
                </button>;
              }
              const state = states.get(block.id)!;
              const related = focus.blocks.has(block.id);
              const active = showRelated && !mainOnly && block.id === activeNoteId;
              const shared = !!sourceFocus && highlights(block.id);
              const className = [
                moving?.target === block.id ? 'kb-remount' : '',
                shared ? 'kb-source-highlight' : sourceFocus ? 'kb-source-muted' : related ? 'highlighted' : focus.blocks.size && !draft && (tool || !reading) ? 'dimmed' : '',
                sourceTarget === block.id || (tool?.kind === 'trace' && tool.id === block.id) || (!tool && !sourceFocus && !hoveredEdge && (focusId === block.id || (active && focusId == null))) ? 'focused' : '', flashBlockId === block.id ? 'flash' : '',
                returnedBlockId === block.id || materializing.get(block.id) === null ? 'kb-card-returned' : '',
                showingNext && suggestedNextId === block.id ? 'kb-next-block' : '',
              ].join(' ');
              if (block.materializationStatus !== 'ready') return <GrowingCanvasCard key={block.id}
                block={block} box={box} className={className} priorityPending={!!pendingPriorityBlockIds?.has(block.id)}
                onPrioritize={onPrioritizeBlock && (() => onPrioritizeBlock(block.id))} onHover={setHoveredBlockId} />;
              return <CanvasCard key={block.id} tone={showRelated ? blockTone(block.id) : undefined} interest={interest} block={block} box={box} state={state} showCode={streamingGraph}
                unread={cardMode === 'study' && !openedBlockIds?.has(block.id) && !state.stageProgress && !blockRetention?.[block.id]
                  && (blockProgress?.[block.id] ?? 'unassessed') === 'unassessed'}
                growingFrom={materializing.get(block.id) ?? undefined}
                onAdjust={onAdjustBlock && (() => onAdjustBlock(block))} feedbackSelected={feedbackBlockId === block.id}
                progress={interest ? undefined : blockProgress?.[block.id]} blocker={state.status === 'locked' ? adapted.blockById.get(state.blockingPrerequisiteIds[0]) : undefined}
                className={className} cardMode={cardMode} expanded={popoverBlockId === block.id} previewId={previewId} selected={!!selectedBlockIds?.has(block.id)}
                inProjectPath={!!pathBlockIds?.has(block.id)} suggestedNext={suggestedNextId === block.id && state.status === 'ready'}
                retention={interest ? undefined : blockRetention?.[block.id]} justRecharged={rechargedBlockIds?.has(block.id)}
                assessmentReviewDue={!interest && assessmentDueBlockIds?.has(block.id)}
                onRecharge={onRechargeBlock && (() => onRechargeBlock(block.id))}
                onLocate={sourceTool && shared ? () => setTool({ ...sourceTool, blockId: block.id }) : undefined}
                canPreview={!!showRelated && !tool && !draft && !onAdjustBlock && !(isStagePreview && state.status === 'locked')}
                onToggle={() => {
                  if (showRelated) {
                    setRelatedId(block.id);
                    setReading(undefined);
                    onSelectBlock?.(block.id);
                  }
                  setPopoverBlockId(current => current === block.id ? null : block.id);
                }}
                onPlan={onToggleBlockSelection && (() => onToggleBlockSelection(block.id))}
                onFullscreen={() => openFullscreen(block.id)}
                onOpenBlockChat={isStagePreview && cardMode === 'study' && state.status === 'locked' ? undefined : openBlockChat}
                onHover={setHoveredBlockId} />;
            }))}
          </div>
          </div>
        </div>
        </ContextMenuTrigger>
        <ContextMenuContent className="um-native-menu">
          {menuBlock !== undefined ? <>
            {relatedChats && <ContextMenuSub>
              <ContextMenuSubTrigger disabled={!chats.length}>
                <ChatCircleDots size={15} />{t(chats.length ? '相关对话' : '暂无相关对话')}
              </ContextMenuSubTrigger>
              <ContextMenuSubContent className="um-native-menu max-h-[50vh] w-64 overflow-y-auto">
                {chats.map((chat, index) => <ContextMenuItem key={index} onSelect={() => {
                  setRelatedId(menuBlock);
                  chat.open();
                }}>
                  <div className="min-w-0">
                    <div className="truncate">{chat.title}</div>
                    <div className="truncate text-xs text-muted-foreground">{chat.text}</div>
                  </div>
                </ContextMenuItem>)}
              </ContextMenuSubContent>
            </ContextMenuSub>}
            <ContextMenuItem disabled={!states.get(menuBlock)?.prerequisiteIds.length}
              onSelect={() => setTool({ kind: 'trace', id: menuBlock })}>
              <Graph size={15} />{t(states.get(menuBlock)?.prerequisiteIds.length ? '我需要先学什么' : '没有前置知识')}
            </ContextMenuItem>
          </> : <>
            {onAskBlocks && <ContextMenuItem onSelect={() => setTool({ kind: 'select', ids: [] })}>
              <Selection size={15} />{t('框选知识块')}<span className="ml-auto pl-3 text-xs text-muted-foreground">{t('Shift + 拖动')}</span>
            </ContextMenuItem>}
            <ContextMenuItem disabled={!Object.keys(positions).length} onSelect={resetPositions}>
              <ArrowCounterClockwise size={15} />{t('恢复默认布局')}
            </ContextMenuItem>
          </>}
        </ContextMenuContent>
        </ContextMenu>
        {canDrop && onAskBlocks && <PassageTools onAsk={onAskBlocks} onPick={(pin, question) => {
          setDraft({ x: view.left + w / 2, y: view.top + Math.min(120, h / 3),
            ...(question ? { question: t('请解释这段原文：「{0}」', { 0: pin.text }) } : { item: { kind: 'pin', title: pin.text, pin } }) });
        }} />}
        {review && showRelated && !tool && !draft && !dragging && <div className="kb-selection-dock w-max" role="group" aria-label={t('疑问复习')}>
          <span className="truncate" title={review.question.text}>{review.question.text}</span>
          {unresolved.length > 1 && <>
            <button type="button" className="kb-icon-btn" aria-label={t('上一个疑问')} disabled={!reviewIndex}
              onClick={() => reviewAt(reviewIndex - 1)}><CaretLeft size={15} /></button>
            <span>{reviewIndex + 1} / {unresolved.length}</span>
            <button type="button" className="kb-icon-btn" aria-label={t('下一个疑问')} disabled={reviewIndex + 1 === unresolved.length}
              onClick={() => reviewAt(reviewIndex + 1)}><CaretRight size={15} /></button>
          </>}
          <Button size="sm" variant="ghost" onClick={() => toggleQuestion(review.block.id, review.question)}>{t('我弄懂了')}</Button>
          <button type="button" className="kb-icon-btn" aria-label={t('退出复习')} onClick={() => reviewAt(-1)}><X size={15} /></button>
        </div>}
        {tool && showRelated && !dragging && <div className="kb-selection-dock" role="group" aria-label={t('已选知识块操作')}>
          {tool.kind === 'source' ? <>
            <FileText className="shrink-0" size={16} />
            <span className="truncate" title={tool.title}>{tool.title}</span>
            {treeSources.isFetching ? <span>{t('查找中…')}</span>
              : treeSources.isError ? <Button size="sm" variant="ghost" onClick={() => void treeSources.refetch()}>{t('重试')}</Button>
              : !sourceBlocks.length ? <span>{t('暂无关联知识块')}</span> : <>
                <button type="button" className="kb-icon-btn" aria-label={t('上一个关联知识块')} disabled={sourceIndex <= 0}
                  onClick={() => setTool({ ...tool, blockId: sourceBlocks[sourceIndex - 1] })}><CaretLeft size={15} /></button>
                <span>{sourceIndex + 1} / {sourceBlocks.length}</span>
                <button type="button" className="kb-icon-btn" aria-label={t('下一个关联知识块')} disabled={sourceIndex >= sourceBlocks.length - 1}
                  onClick={() => setTool({ ...tool, blockId: sourceBlocks[sourceIndex + 1] })}><CaretRight size={15} /></button>
              </>}
          </> : tool.kind === 'trace' ? <span className="truncate">{t('「{0}」的前置知识', { 0: adapted.blockById.get(tool.id)?.shortTitle })}</span>
            : picking ? <span>{t('拖动框选知识块')}</span> : <>
              <span>{t('已选 {0} 个知识块', { 0: tool.ids.length })}</span>
              <Button type="button" size="sm" variant="ghost" onClick={() => askSelection('ask')}>{t('问小宇')}</Button>
              {tool.ids.length > 1 && <Button type="button" size="sm" variant="ghost" onClick={() => askSelection('compare')}>{t('比较异同')}</Button>}
              <Button type="button" size="sm" variant="ghost" onClick={() => askSelection('practice')}>{t('综合练习')}</Button>
            </>}
          <button type="button" className="kb-icon-btn" aria-label={t('关闭')} onClick={closeTool}><X size={15} /></button>
        </div>}
        {canvasControls && <div className="kb-zoom-controls" role="group" aria-label={t('画布缩放')}>
          <button type="button" className="kb-icon-btn" aria-label={t('缩小画布')} title={t('缩小画布')} disabled={zoom <= minZoom}
            onClick={() => zoomTo(zoom - .15)}><Minus size={16} /></button>
          <button type="button" className="kb-zoom-value" title={t('恢复原始缩放')} aria-label={`${t('恢复原始缩放')} · ${zoomPercent}%`}
            onClick={() => zoomTo(1)}>{zoomPercent}%</button>
          <button type="button" className="kb-icon-btn" aria-label={t('放大画布')} title={t('放大画布')} disabled={zoom >= 1.6}
            onClick={() => zoomTo(zoom + .15)}><Plus size={16} /></button>
          <button type="button" className="kb-icon-btn" aria-label={t('适应画布')} title={t('适应画布')}
            onClick={() => zoomTo(fitZoom)}><ArrowsInSimple size={17} /></button>
        </div>}
        {!!adapted.blocks.length && w > 0 && h > 0 && !draft && (showRelated
          ? w >= 340 && (displayGeometry.width > w * 1.3 || displayGeometry.height > h * 1.3)
          : Math.round(displayGeometry.width) > w || Math.round(displayGeometry.height) > h) &&
          <CanvasMinimap autoHide={!!showRelated} geometry={displayGeometry} states={states} view={view} highlighted={focus.blocks}
          focused={hoveredEdge ? null : sourceTarget ?? focusId ?? relatedId ?? null} viewportRef={viewportRef} />}
        {canvasStatus}
        {preview && <BlockPreview key={preview.id} id={previewId} block={preview} box={displayGeometry.blockBoxes.get(preview.id)!} view={view}
          blockers={states.get(preview.id)!.status === 'locked' ? states.get(preview.id)!.blockingPrerequisiteIds.map(id => adapted.blockById.get(id)!) : []}
          selected={!!selectedBlockIds?.has(preview.id)} onClose={closePreview} onJump={jumpToBlock}
          onStudy={(!onOpenBlockChat || onStudyBlock) ? () => study(preview.id) : undefined}
          onPlan={onToggleBlockSelection && (() => onToggleBlockSelection(preview.id))}
          onFullscreen={cardMode ? undefined : () => openFullscreen(preview.id)} onOpenBlockChat={openBlockChat} studyLabel={studyLabel}
          onLocate={onLocateBlock && pathBlockIds?.has(preview.id) ? () => onLocateBlock(preview.id) : undefined} />}
        {canvasTopSlot}
        {renderFeedback?.({ w, h }, feedbackBox && { ...feedbackBox, x: feedbackBox.x - view.left, y: feedbackBox.y - view.top })}
      </div>
      {tooltipElement}
      {fullscreen && <FullscreenBlock block={fullscreen} tree={tree} onClose={closeFullscreen}
        onReset={resetView} onJump={jumpToBlock} onStudyBlock={onStudyBlock ? study : undefined}
        onOpenBlockChat={openBlockChat} />}
    </div>
  );
}
