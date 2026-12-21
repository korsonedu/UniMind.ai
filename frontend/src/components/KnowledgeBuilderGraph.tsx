import { SearchClear } from '@/components/ui/search-clear';
import { clearSearchOnEscape } from '@/components/ui/search-clear-keyboard';
import { isInterestLearning } from '@/lib/learningPolicy';
import { t, useLocale } from '@/i18n';
import {
  ArrowsInSimple, ArrowsOutSimple, Bank, BookOpen, CaretDown, ChartLineUp, ChatCircleDots, Check,
  Compass, Database, Graph, LockSimple, MagnifyingGlass, MapTrifold, Minus, Plus, Stack, X,
} from '@phosphor-icons/react';
import { useCallback, useEffect, useEffectEvent, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, MouseEvent as ReactMouseEvent, PointerEvent as ReactPointerEvent, ReactNode, RefObject } from 'react';
import type { BaselineSummary, BlockRetentionMap, KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import type { ProjectBlockStageProgress } from '@/lib/projectLearning';
import { inferAtomDifficultyTier, KNOWLEDGE_MICRO_LESSONS_ENABLED, resolvePublicAssetLink } from '@/lib/knowledgeBuilderApi';
import {
  adaptKnowledgeTree, computeCanvasGeometry, computeColumnLayout, computeOuterWireRoutes,
  deriveBlockStates, placeBlockPreview, roundedOrthoPath,
  type AdaptedBlock, type AdaptedEdge, type AdaptedStep, type BlockLearningState, type BoxRect,
} from '@/lib/knowledgeBuilderLayout';

export type KnowledgeGraphViewport = { left: number; top: number; zoom: number };
export type KnowledgeGraphReturn = { blockId: number; nextBlockId?: number };

interface KnowledgeBuilderGraphProps {
  guided?: boolean;
  blockProgress?: Record<number, string>;
  stageProgress?: Readonly<Record<number, ProjectBlockStageProgress>>;
  tree: KnowledgeTreeBuildDetail;
  centerInViewport?: boolean;
  canvasControls?: boolean;
  viewportMemory?: Map<string, KnowledgeGraphViewport>;
  returnFocus?: KnowledgeGraphReturn;
  cardMode?: 'study' | 'scope';
  headerLeftSlot?: ReactNode;
  headerRightSlot?: ReactNode;
  canvasStatus?: ReactNode;
  autoEnterEntryBlock?: boolean;
  onEntryAutoEnterHandled?: () => void;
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
  function showTooltip(event: ReactMouseEvent<SVGElement>, title: string, body: string) {
    setTooltip({
      title, body,
      x: Math.max(12, Math.min(event.clientX + 12, window.innerWidth - 372)),
      y: Math.max(12, Math.min(event.clientY + 12, window.innerHeight - 100)),
    });
  }
  const hideTooltip = () => setTooltip(null);
  const tooltipElement = tooltip && (
    <div className="kb-edge-tooltip show" style={{ left: tooltip.x, top: tooltip.y }} role="tooltip">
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

function CanvasCard({
  block, box, state, interest, progress, blocker, className, cardMode, expanded, selected, inProjectPath,
  retention, assessmentReviewDue, justRecharged, onRecharge, onToggle, onPlan, onFullscreen, onOpenBlockChat,
  onHover, previewId, showCode, growingFrom, onAdjust, feedbackSelected, suggestedNext,
}: {
  block: AdaptedBlock;
  box: BoxRect;
  state: BlockLearningState;
  interest: boolean;
  progress?: string;
  blocker: AdaptedBlock | undefined;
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
  feedbackSelected?: boolean;
  suggestedNext?: boolean;
}) {
  const stageStatus = state.stageProgress?.status;
  const stageReviewDue = !interest && !!state.stageProgress?.review_atom_id;
  const readyForRecall = stageReviewDue || assessmentReviewDue;
  const openAssessmentReview = cardMode === 'study' && assessmentReviewDue && !stageReviewDue ? onRecharge : undefined;
  const ulp = state.stageProgress?.ulp;
  const stageLabel = ulp ? t({ practice: '跟练中', applied: '已完成变式', recheck: '待复查' }[ulp])
    : interest ? t(state.status === 'completed' ? '已了解'
    : stageStatus === 'exploring' || state.completedSteps > 0 ? '探索中' : '未探索')
    : stageStatus === 'exploring' ? t('学习中') : readyForRecall ? t('待闭卷回血') : stageStatus === 'mastered' ? t('长期掌握')
    : stageStatus === 'initial' ? t('初通完成') : undefined;
  const status = stageLabel ?? t({ completed: '已掌握', ready: '可学', locked: '前置锁定' }[state.status]);
  const progressLabel = blocker
    ? t('需先学：{0}', { 0: blocker.shortTitle })
    : t(progress === 'review' || progress === 'recheck' ? '按学习状态估算：{0} / {1} 步' : '{0} / {1} 步', {
      0: state.completedSteps, 1: state.totalSteps,
    });
  const actionLabel = cardMode === 'study' && (openAssessmentReview || onOpenBlockChat) ? t(readyForRecall ? '闭卷回血' : suggestedNext || stageStatus === 'exploring' ? '继续学习' : '进入学习')
    : cardMode === 'scope' ? t('选择') : undefined;
  const onStudy = openAssessmentReview ?? (onOpenBlockChat && (() => onOpenBlockChat(block.id, block)));
  const onActivate = onAdjust ?? (cardMode === 'study' ? onStudy : cardMode === 'scope' ? onPlan : onToggle);
  const ScopeIcon = selected ? Check : Plus;
  const accessibilityLabel = [showCode ? block.code : '', block.shortTitle, status, ulp && !blocker ? '' : progressLabel,
    block.hasSourceAlignment ? t('原文已对齐') : '', inProjectPath ? t('当前项目路径中的知识块') : '', onAdjust ? t('提出修改意见') : actionLabel]
    .filter(Boolean).join(' · ');
  const memoryLabel = retention && t(RETENTION_LABELS[retention.state], { 0: retention.retention });
  const canRecharge = retention && retention.state !== 'fresh' && onRecharge;
  return (
    <article className={`kb-card ${className}${justRecharged && retention?.state === 'fresh' ? ' kb-retention-bloom' : ''}`}
      data-block-id={block.id} data-state={state.status} data-depth={state.lockDepth} data-retention-state={retention?.state}
      data-in-project-path={inProjectPath || undefined} data-card-mode={cardMode} data-materialization-status="ready"
      data-materializing={!!growingFrom || undefined}
      data-feedback-selected={feedbackSelected || undefined} data-separate-study={!!(onAdjust && onStudy) || undefined}
      data-stage-progress={stageStatus} data-stage-recall={readyForRecall || undefined} data-suggested-next={suggestedNext || undefined}
      style={{ left: box.x, top: box.y, width: box.w, height: box.h, '--kb-color': block.color,
        '--kb-retention-level': retention && `${retention.retention}%` } as CSSProperties}
      onMouseEnter={() => onHover(block.id)} onMouseLeave={() => onHover(null)}>
      <button type="button" className="kb-toggle" aria-expanded={onAdjust ? !!feedbackSelected : cardMode ? undefined : expanded}
        aria-haspopup={onAdjust || !cardMode || openAssessmentReview ? 'dialog' : undefined}
        aria-controls={!cardMode && expanded ? previewId : undefined} aria-pressed={cardMode === 'scope' ? selected : undefined}
        title={`${block.domainTitle} · ${block.shortTitle}`}
        aria-label={accessibilityLabel}
        disabled={!onActivate} onClick={onActivate}>
        <span className="kb-card-heading">
          {showCode ? <span className="kb-streaming-code">{block.code}</span> : <DomainIcon block={block} />}
          <strong>{block.shortTitle}</strong>
        </span>
        <span className="kb-card-footer">
          {block.hasSourceAlignment ? <span className="kb-source-aligned">📌 {t('原文已对齐')}</span>
            : <span className="kb-step-dots" aria-hidden="true">{state.dots.map((dot, index) => <i key={index} data-progress={dot} />)}</span>}
          {blocker ? <span className="kb-lock" title={progressLabel}>
            <LockSimple size={12} /><span>{blocker.shortTitle}</span>
          </span> : stageLabel ? <span className="kb-stage-progress">{stageLabel}</span>
            : <ProgressTally state={state} label={progressLabel} />}
          {actionLabel && !onAdjust && <span className="kb-card-action" aria-hidden="true">
            {cardMode === 'scope' && <ScopeIcon size={13} />}
            {cardMode === 'scope' && selected ? t('已选择') : actionLabel}
          </span>}
        </span>
      </button>
      {onAdjust && onStudy && actionLabel && <button type="button" className="kb-card-action kb-card-learn"
        aria-label={`${actionLabel} · ${block.shortTitle}`} onClick={onStudy}>{actionLabel}</button>}
      {growingFrom && <span className="kb-card-placeholder" aria-hidden="true">
        <span className="kb-toggle"><GrowingCardContent block={growingFrom} label={t('生长中…')} /></span>
      </span>}
      {memoryLabel && (canRecharge ? <button type="button" className="kb-retention-badge" title={t('10 秒回血')}
        aria-label={t('10 秒回血：{0} · {1}', { 0: block.shortTitle, 1: memoryLabel })}
        aria-haspopup="dialog" onClick={onRecharge}>{memoryLabel}</button>
        : <span className="kb-retention-badge">{memoryLabel}</span>)}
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
    <span className="kb-card-heading"><span className="kb-streaming-code">{block.code}</span><strong>{block.shortTitle}</strong></span>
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
      <GrowingCardContent block={block} failed={failed} label={`${prioritized ? '⚡ ' : failed ? '↻ ' : ''}${label}`} />
    </button>
  </article>;
}

function EntryAutoStart({ onEnter, onStay }: { onEnter: () => void; onStay: () => void }) {
  const [seconds, setSeconds] = useState(3);
  const enterAfterCountdown = useEffectEvent(onEnter);
  useEffect(() => {
    const end = Date.now() + 3000;
    const timer = window.setInterval(() => {
      const remaining = Math.ceil((end - Date.now()) / 1000);
      if (remaining > 0) setSeconds(remaining);
      else {
        window.clearInterval(timer);
        enterAfterCountdown();
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <div className="kb-entry-autostart">
    <span role="timer">⚡ {t('B01 已抢跑就绪！{0} 秒后自动进入学习', { 0: seconds })}</span>
    <span className="kb-entry-actions">
      <button type="button" className="kb-entry-start" onClick={onEnter}>{t('立刻进入 B01 →')}</button>
      <button type="button" className="kb-entry-stay" onClick={onStay}>{t('留在图谱')}</button>
    </span>
  </div>;
}

type CanvasView = { left: number; top: number; w: number; h: number };

function BlockPreview({ block, blockers, id, box, view, selected, onClose, onJump, onStudy, onPlan, onFullscreen, onOpenBlockChat, onLocate, studyLabel }: {
  block: AdaptedBlock; blockers: AdaptedBlock[]; id: string; box: BoxRect; view: CanvasView; selected: boolean;
  onClose: () => void; onJump: (id: number) => void; onStudy?: () => void; onPlan?: () => void; onFullscreen: () => void;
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
  useEffect(() => {
    if (visible) ref.current?.focus({ preventScroll: true });
  }, [block.id, visible]);
  return (
    <section ref={ref} id={id} className="kb-popover" role="dialog" aria-labelledby={`${id}-title`} tabIndex={-1}
      style={{ ...position, maxHeight: Math.max(0, view.h - 24), visibility: visible ? 'visible' : 'hidden', '--kb-color': block.color } as CSSProperties}>
      <div className="kb-preview-header">
        <div className="kb-preview-domain"><DomainIcon block={block} />{block.domainTitle}</div>
        <div className="kb-preview-tools">
          {!onOpenBlockChat && <button type="button" className="kb-icon-btn" title={t('全屏查看步骤图')} aria-label={t('全屏查看步骤图')} onClick={onFullscreen}><ArrowsOutSimple size={16} /></button>}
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
          const detail = step.branchCondition || coreNames.join(' · ') || step.role;
          return <li key={step.id}>
            <i data-tier={tier} aria-hidden="true" />
            <div>
              <small>{t('第 {0} 步', { 0: index + 1 })}{tier && ` · ${t({ L1: '基础', L2: '辨析', L3: '攻坚' }[tier])}`}</small>
              <strong>{step.title}</strong>{detail && <span title={detail}>{detail}</span>}
            </div>
          </li>;
        })}</ol>
      </div>
      <div className="kb-preview-footer">
        {onOpenBlockChat && <>
          <button type="button" className="kb-start" onClick={() => onOpenBlockChat(block.id, block)}>
            <ChatCircleDots size={15} aria-hidden="true" />{t('一键进入小宇学习')}
          </button>
          <button type="button" className="kb-preview-action" onClick={onFullscreen}>
            <ArrowsOutSimple size={15} aria-hidden="true" />{t('全屏查看步骤图')}
          </button>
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

function CanvasMinimap({ geometry, states, view, highlighted, focused, viewportRef }: {
  geometry: ReturnType<typeof computeCanvasGeometry>;
  states: Map<number, BlockLearningState>;
  view: CanvasView; highlighted: Set<number>; focused: number | null;
  viewportRef: RefObject<HTMLDivElement | null>;
}) {
  const offset = useRef<{ x: number; y: number } | null>(null);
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
    <div className="kb-minimap">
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
  pathBlockIds, onLocateBlock, studyLabel, onOpenBlockChat, cardMode, canvasStatus,
  autoEnterEntryBlock, onEntryAutoEnterHandled, onPrioritizeBlock, pendingPriorityBlockIds,
  blockRetention, assessmentDueBlockIds, rechargedBlockIds, onRechargeBlock,
  onAdjustBlock, feedbackBlockId, viewportMemory, returnFocus,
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
  const activeEdges = useMemo(() => adapted.edges.filter(edge => edge.isRetained), [adapted.edges]);
  const layout = useMemo(() => computeColumnLayout(adapted.blocks, activeEdges), [adapted.blocks, activeEdges]);
  const [view, setView] = useState<CanvasView>({ left: 0, top: 0, w: 0, h: 0 });
  const { w, h } = view;
  const rechargeInset = canvasTopSlot && blockRetention && Object.keys(blockRetention).length ? RECHARGE_CANVAS_TOP_INSET : 0;
  const geometry = useMemo(() => computeCanvasGeometry(layout, rechargeInset, centerInViewport ? { w, h } : undefined),
    [centerInViewport, layout, w, h, rechargeInset]);
  const [zoomView, setZoomView] = useState(() => viewportMemory?.get(tree.id));
  const zoom = zoomView?.zoom ?? 1;
  const pendingZoom = useRef(zoomView);
  const mapX = canvasControls ? Math.max(0, (w - geometry.width * zoom) / 2) : 0;
  const mapY = canvasControls ? Math.max(0, (h - geometry.height * zoom) / 2) : 0;
  const displayGeometry = useMemo(() => ({ ...geometry,
    width: Math.max(w, geometry.width * zoom), height: Math.max(h, geometry.height * zoom),
    blockBoxes: new Map([...geometry.blockBoxes].map(([id, box]) => [id,
      { x: box.x * zoom + mapX, y: box.y * zoom + mapY, w: box.w * zoom, h: box.h * zoom }])),
  }), [geometry, w, h, zoom, mapX, mapY]);
  const feedbackBox = feedbackBlockId === undefined ? undefined : displayGeometry.blockBoxes.get(feedbackBlockId);
  const routes = useMemo(() => computeOuterWireRoutes({
    ...geometry, headerBoxes: geometry.blockBoxes, activeEdges,
  }), [activeEdges, geometry]);
  const states = useMemo(() => deriveBlockStates(adapted.blocks, guided ? [] : activeEdges, blockProgress, stageProgress, interest),
    [adapted.blocks, activeEdges, guided, blockProgress, stageProgress, interest]);
  const suggestedNextId = returnFocus && states.get(returnFocus.blockId)?.status === 'completed' ? returnFocus.nextBlockId : undefined;
  const isStagePreview = tree.requirements?.stage_preview === 'finance_431_stage_preview';

  const [hoveredBlockId, setHoveredBlockId] = useState<number | null>(null);
  const [hoveredEdge, setHoveredEdge] = useState<AdaptedEdge | null>(null);
  const [popoverBlockId, setPopoverBlockId] = useState<number | null>(null);
  const [fullscreenBlockId, setFullscreenBlockId] = useState<number | null>(null);
  const [flashBlockId, setFlashBlockId] = useState<number | null>(null);
  const flashTimer = useRef<number | undefined>(undefined);
  const viewportRef = useRef<HTMLDivElement>(null);
  const [returnedBlockId, setReturnedBlockId] = useState(returnFocus?.blockId);
  const positionedReturn = useRef(false);
  const [search, setSearch] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const searchTrigger = useRef<HTMLButtonElement>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const [entrySettled, setEntrySettled] = useState(false);
  const entrySettledRef = useRef(false);
  const { showTooltip, hideTooltip, tooltipElement } = useWireTooltip();
  const previewId = `${uid}-preview`;
  const previewBlock = popoverBlockId === null ? undefined : adapted.blockById.get(popoverBlockId);
  const fullscreenBlock = fullscreenBlockId === null ? undefined : adapted.blockById.get(fullscreenBlockId);
  const preview = !cardMode && previewBlock?.materializationStatus === 'ready' ? previewBlock : undefined;
  const fullscreen = !cardMode && fullscreenBlock?.materializationStatus === 'ready' ? fullscreenBlock : undefined;
  const entryBlock = adapted.entryBlockId === null ? undefined : adapted.blockById.get(adapted.entryBlockId);
  const fastEntry = autoEnterEntryBlock && !entrySettled && (onOpenBlockChat || onStudyBlock) &&
    entryBlock?.materializationStatus === 'ready' ? entryBlock : undefined;

  const searchTerm = normalizeTopicName(search);
  const searchResults = useMemo(() => searchTerm ? adapted.blocks.filter(block =>
    [block.shortTitle, block.code, block.narrativeSummary, ...block.steps.flatMap(step => step.atoms.map(item => item.atom.name))]
      .some(value => normalizeTopicName(value).includes(searchTerm))) : [], [adapted.blocks, searchTerm]);

  function closeSearch() {
    setSearch('');
    setSearchOpen(false);
  }

  const focusId = hoveredBlockId ?? (cardMode ? flashBlockId : popoverBlockId);
  const focus = useMemo(() => {
    const blocks = new Set<number>();
    const edges = new Set<number>();
    if (hoveredEdge) {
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
  }, [activeEdges, hoveredEdge, focusId]);

  const syncView = useCallback(() => {
    const el = viewportRef.current!;
    const { scrollLeft: left, scrollTop: top, clientWidth: w, clientHeight: h } = el;
    if (w && h) viewportMemory?.set(tree.id, { left, top, zoom });
    setView(prev => prev.left === left && prev.top === top && prev.w === w && prev.h === h ? prev : { left, top, w, h });
  }, [tree.id, viewportMemory, zoom]);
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
    if (!returnFocus || positionedReturn.current || !w || !h) return;
    const viewport = viewportRef.current!;
    const box = displayGeometry.blockBoxes.get(returnFocus.blockId);
    if (!box) return;
    positionedReturn.current = true;
    const { scrollLeft: left, scrollTop: top } = viewport;
    if (box.x + box.w <= left || box.x >= left + w || box.y + box.h <= top || box.y >= top + h) {
      viewport.scrollTo({ left: box.x - (w - box.w) / 2, top: box.y - (h - box.h) / 2, behavior: 'instant' });
      syncView();
    }
    viewport.querySelector<HTMLButtonElement>(`[data-block-id="${returnFocus.blockId}"] .kb-toggle`)?.focus({ preventScroll: true });
  }, [returnFocus, displayGeometry, syncView, w, h]);

  function zoomTo(requested: number, point?: { x: number; y: number }) {
    const viewport = viewportRef.current;
    const next = Math.max(.4, Math.min(1.6, requested));
    const previousZoom = pendingZoom.current?.zoom ?? zoom;
    if (!viewport || next === previousZoom) return;
    const { x, y } = point ?? { x: w / 2, y: h / 2 };
    const ratio = next / previousZoom;
    function anchoredOffset(scroll: number, pointer: number, viewportSize: number, mapSize: number) {
      const oldInset = Math.max(0, (viewportSize - mapSize * previousZoom) / 2);
      const newInset = Math.max(0, (viewportSize - mapSize * next) / 2);
      const offset = (scroll + pointer - oldInset) * ratio + newInset - pointer;
      return Math.max(0, Math.min(offset, mapSize * next - viewportSize));
    }
    pendingZoom.current = {
      zoom: next,
      left: anchoredOffset(pendingZoom.current?.left ?? viewport.scrollLeft, x, w, geometry.width),
      top: anchoredOffset(pendingZoom.current?.top ?? viewport.scrollTop, y, h, geometry.height),
    };
    setZoomView(pendingZoom.current);
  }
  const wheelZoom = useEffectEvent((event: WheelEvent) => {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    const rect = viewportRef.current!.getBoundingClientRect();
    const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? h : 1);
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
    if (popoverBlockId === null) return;
    function handleEscape(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      focusCard(popoverBlockId!);
      setPopoverBlockId(null);
    }
    window.addEventListener('keydown', handleEscape);
    return () => window.removeEventListener('keydown', handleEscape);
  }, [popoverBlockId]);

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
  function settleEntry() {
    if (!autoEnterEntryBlock || entrySettledRef.current) return;
    entrySettledRef.current = true;
    setEntrySettled(true);
    onEntryAutoEnterHandled?.();
  }
  const openBlockChat = onOpenBlockChat && ((id: number, block: AdaptedBlock) => {
    syncView();
    settleEntry();
    setPopoverBlockId(null);
    setFullscreenBlockId(null);
    setHoveredBlockId(null);
    setHoveredEdge(null);
    hideTooltip();
    onOpenBlockChat(id, block);
  });
  function study(id: number, atomId?: number | null) {
    if (onStudyBlock) {
      settleEntry();
      setPopoverBlockId(null);
      setFullscreenBlockId(null);
      setHoveredBlockId(null);
      onStudyBlock(id, atomId);
    } else {
      openFullscreen(id);
    }
  }
  function jumpToBlock(id: number) {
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
    setFlashBlockId(id);
    window.clearTimeout(flashTimer.current);
    flashTimer.current = window.setTimeout(() => setFlashBlockId(null), 1400);
  }
  function resetView() {
    setSearch('');
    setPopoverBlockId(null);
    setFullscreenBlockId(null);
    setHoveredBlockId(null);
    setHoveredEdge(null);
    setFlashBlockId(null);
    hideTooltip();
    viewportRef.current?.scrollTo({ left: 0, top: 0, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' });
  }

  const dragRef = useRef({ active: false, moved: false, x: 0, y: 0, left: 0, top: 0 });
  const [dragging, setDragging] = useState(false);
  function finishDrag() {
    dragRef.current.active = false;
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
          <button type="button" className="kb-icon-btn" onClick={resetView} aria-label={t('回到起点')} title={t('回到起点')}><Compass size={18} /></button>
          {headerRightSlot}
        </div>
      </header>
      <div className="kb-canvas-shell">
        <div ref={viewportRef} className={`kb-viewport${dragging ? ' dragging' : ''}`} onScroll={syncView}
          tabIndex={0} role="region" aria-label={t('知识结构画布')}
          onPointerDown={event => {
            if (event.button !== 0) return;
            const el = event.currentTarget;
            dragRef.current = {
              active: event.pointerType === 'mouse' && !(event.target as Element).closest('button.kb-retention-badge'),
              moved: false, x: event.clientX, y: event.clientY,
              left: el.scrollLeft, top: el.scrollTop,
            };
          }}
          onPointerMove={event => {
            const drag = dragRef.current;
            if (!drag.active || event.buttons !== 1) return;
            const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
            if (!drag.moved) {
              if (Math.hypot(dx, dy) < 5) return;
              drag.moved = true;
              event.currentTarget.setPointerCapture(event.pointerId);
              setDragging(true);
              setHoveredBlockId(null);
              setHoveredEdge(null);
              hideTooltip();
            }
            event.currentTarget.scrollTo(drag.left - dx, drag.top - dy);
          }}
          onPointerUp={finishDrag} onPointerCancel={finishDrag} onLostPointerCapture={finishDrag}
          onClickCapture={event => {
            if (dragRef.current.moved && event.detail > 0) { event.stopPropagation(); event.preventDefault(); }
          }}
          onClick={event => {
            if (!(event.target as Element).closest('.kb-card, .edge-group')) setPopoverBlockId(null);
          }}>
          <div className="kb-pan-surface" style={{ width: displayGeometry.width, height: displayGeometry.height }}>
          <div className="kb-map" style={{ width: geometry.width, height: geometry.height, left: mapX, top: mapY,
            transform: zoom === 1 ? undefined : `scale(${zoom})` }}>
            <svg className="kb-wires" width={geometry.width} height={geometry.height} aria-hidden="true">
              <defs>
                {Object.entries({ default: '--kb-wire', ready: '--kb-wire-ready', active: '--kb-accent', fresh: '--kb-wire-fresh', fading: '--kb-wire-fading' }).map(([name, color]) => <marker key={name} id={`${uid}-${name}`} viewBox="0 0 10 10"
                  refX="9" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
                  <path d="M1 1 9 5 1 9Z" fill={`var(${color})`} />
                </marker>)}
              </defs>
              {routes.map(({ edge, d }) => {
                const active = focus.edges.has(edge.id);
                const span = Math.abs(geometry.columnIndexByBlockId.get(edge.from)! - geometry.columnIndexByBlockId.get(edge.to)!);
                const cls = active ? 'active' : focus.blocks.size ? 'dimmed' : span === 1 ? '' : 'quiet';
                const from = blockRetention?.[edge.from]?.state;
                const to = blockRetention?.[edge.to]?.state;
                const decaying = from === 'fading' || from === 'rusty' || to === 'fading' || to === 'rusty';
                const memoryState = decaying ? 'fading' : from === 'fresh' && to === 'fresh' ? 'fresh' : undefined;
                const bi = edge.kind === 'bidirectional';
                const fog = adapted.blockById.get(edge.from)?.materializationStatus !== 'ready' ||
                  adapted.blockById.get(edge.to)?.materializationStatus !== 'ready';
                const readyWire = streamingGraph && !fog;
                const reveal = !fog && (materializing.has(edge.from) || materializing.has(edge.to));
                const maskId = `${uid}-wire-${edge.id}`;
                const marker = `url(#${uid}-${(fog ? undefined : memoryState) ?? (active ? 'active' : readyWire ? 'ready' : 'default')})`;
                const fogMarker = `url(#${uid}-${active ? 'active' : 'default'})`;
                const title = `${edge.fromCode} ${bi ? '↔' : '→'} ${edge.toCode}`;
                const body = edge.rationale || t('跨块先修推理连线');
                return <g className="edge-group" key={edge.id}
                  onMouseEnter={event => { setHoveredEdge(edge); showTooltip(event, title, body); }}
                  onMouseMove={event => showTooltip(event, title, body)}
                  onMouseLeave={() => { setHoveredEdge(null); hideTooltip(); }}>
                  {reveal && <mask id={maskId} maskUnits="userSpaceOnUse" x={0} y={0} width={geometry.width} height={geometry.height}>
                    <path className="kb-wire-materialize-mask" d={d} pathLength={1} />
                  </mask>}
                  {(streamingGraph || fog || reveal) && <path className={`wire-main materialization-fog ${cls}`}
                    data-retiring={reveal || undefined} data-hidden={!fog && !reveal || undefined} d={d}
                    markerEnd={fogMarker} markerStart={bi ? fogMarker : undefined} />}
                  <path className={`wire-main ${cls}`} data-hidden={fog || undefined} data-materialized={readyWire || undefined}
                    data-retention-state={memoryState} d={d} mask={reveal ? `url(#${maskId})` : undefined}
                    markerEnd={marker} markerStart={bi ? marker : undefined} />
                  <path className="wire-hit" d={d} />
                </g>;
              })}
            </svg>
            {layout.columns.map((col, index) => {
              const label = geometry.layerHeaderBoxes[index];
              return <div key={col.layer} className="kb-level" style={{ left: label.x, top: label.y, height: label.h }}>
                {t('第 {0} 层', { 0: col.layer })}
              </div>;
            })}
            {layout.columns.flatMap(col => col.blocks.map(block => {
              const state = states.get(block.id)!;
              const related = focus.blocks.has(block.id);
              const className = [
                related ? 'highlighted' : focus.blocks.size ? 'dimmed' : '',
                !hoveredEdge && focusId === block.id ? 'focused' : '', flashBlockId === block.id ? 'flash' : '',
                returnedBlockId === block.id || materializing.get(block.id) === null ? 'kb-card-returned' : '',
                fastEntry?.id === block.id ? 'kb-entry-pulse' : '',
              ].join(' ');
              const box = geometry.blockBoxes.get(block.id)!;
              if (block.materializationStatus !== 'ready') return <GrowingCanvasCard key={block.id}
                block={block} box={box} className={className} priorityPending={!!pendingPriorityBlockIds?.has(block.id)}
                onPrioritize={onPrioritizeBlock && (() => onPrioritizeBlock(block.id))} onHover={setHoveredBlockId} />;
              return <CanvasCard key={block.id} interest={interest} block={block} box={box} state={state} showCode={streamingGraph}
                growingFrom={materializing.get(block.id) ?? undefined}
                onAdjust={onAdjustBlock && (() => { settleEntry(); onAdjustBlock(block); })} feedbackSelected={feedbackBlockId === block.id}
                progress={interest ? undefined : blockProgress?.[block.id]} blocker={state.status === 'locked' ? adapted.blockById.get(state.blockingPrerequisiteIds[0]) : undefined}
                className={className} cardMode={cardMode} expanded={popoverBlockId === block.id} previewId={previewId} selected={!!selectedBlockIds?.has(block.id)}
                inProjectPath={!!pathBlockIds?.has(block.id)} suggestedNext={suggestedNextId === block.id && state.status === 'ready'}
                retention={interest ? undefined : blockRetention?.[block.id]} justRecharged={rechargedBlockIds?.has(block.id)}
                assessmentReviewDue={!interest && assessmentDueBlockIds?.has(block.id)}
                onRecharge={onRechargeBlock && (() => onRechargeBlock(block.id))}
                onToggle={() => setPopoverBlockId(current => current === block.id ? null : block.id)}
                onPlan={onToggleBlockSelection && (() => onToggleBlockSelection(block.id))}
                onFullscreen={() => openFullscreen(block.id)}
                onOpenBlockChat={isStagePreview && cardMode === 'study' && state.status === 'locked' ? undefined : openBlockChat}
                onHover={setHoveredBlockId} />;
            }))}
          </div>
          </div>
        </div>
        {canvasControls && <div className="kb-zoom-controls" role="group" aria-label={t('画布缩放')}>
          <button type="button" className="kb-icon-btn" aria-label={t('缩小画布')} title={t('缩小画布')} disabled={zoom <= .4}
            onClick={() => zoomTo(zoom - .15)}><Minus size={16} /></button>
          <button type="button" className="kb-zoom-value" title={t('恢复原始缩放')} aria-label={`${t('恢复原始缩放')} · ${Math.round(zoom * 100)}%`}
            onClick={() => zoomTo(1)}>{Math.round(zoom * 100)}%</button>
          <button type="button" className="kb-icon-btn" aria-label={t('放大画布')} title={t('放大画布')} disabled={zoom >= 1.6}
            onClick={() => zoomTo(zoom + .15)}><Plus size={16} /></button>
          <button type="button" className="kb-icon-btn" aria-label={t('适应画布')} title={t('适应画布')}
            onClick={() => zoomTo(Math.min(1, w / geometry.width, h / geometry.height))}><ArrowsInSimple size={17} /></button>
        </div>}
        {!!adapted.blocks.length && <CanvasMinimap geometry={displayGeometry} states={states} view={view} highlighted={focus.blocks}
          focused={hoveredEdge ? null : focusId} viewportRef={viewportRef} />}
        {canvasStatus}
        {fastEntry && <EntryAutoStart key={fastEntry.id} onStay={settleEntry} onEnter={() => {
          if (entrySettledRef.current) return;
          if (openBlockChat) openBlockChat(fastEntry.id, fastEntry);
          else study(fastEntry.id);
        }} />}
        {preview && <BlockPreview key={preview.id} id={previewId} block={preview} box={displayGeometry.blockBoxes.get(preview.id)!} view={view}
          blockers={states.get(preview.id)!.status === 'locked' ? states.get(preview.id)!.blockingPrerequisiteIds.map(id => adapted.blockById.get(id)!) : []}
          selected={!!selectedBlockIds?.has(preview.id)} onClose={closePreview} onJump={jumpToBlock}
          onStudy={(!onOpenBlockChat || onStudyBlock) ? () => study(preview.id) : undefined}
          onPlan={onToggleBlockSelection && (() => onToggleBlockSelection(preview.id))}
          onFullscreen={() => openFullscreen(preview.id)} onOpenBlockChat={openBlockChat} studyLabel={studyLabel}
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
