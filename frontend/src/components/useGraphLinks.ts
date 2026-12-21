import { useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { t } from '@/i18n';
import type { Message } from '@/hooks/useAgentConversation';
import { listTreeSources } from '@/lib/knowledgeBuilderApi';
import type { KnowledgeTreeBuildDetail, SourceAlignmentItem } from '@/types/knowledgeBuilder';
import type { VisualData } from '@/pages/xiaoyu/visuals';
import { useAuthStore } from '@/store/useAuthStore';
import type { ProjectSourceSummary, SourceAnchor } from '@/types/workbench';
import { WorkbenchCitationContext, type GraphPassage } from './workbench/workbenchCitations';

export type GraphExcerpt = { text: string; conversationId?: string; messageKey?: string; noteId?: number; source?: SourceAnchor };
export type GraphAttachment = { kind: 'source'; id: string; title: string } | { kind: 'question'; title: string; understood?: boolean }
  | { kind: 'pin'; title: string; pin: GraphExcerpt };

export function sourcePin(chunk: HTMLElement, text: string): GraphExcerpt {
  return { text, source: { sourceId: chunk.dataset.sourceId!, chunkId: Number(chunk.dataset.graphChunk), quote: text } };
}

export function startGraphDrag(event: PointerEvent, pane: HTMLElement, conversationId: string | undefined,
  onDrag: (item?: GraphAttachment) => void, drop: (item: GraphAttachment, target: HTMLElement, event: PointerEvent) => void) {
  if (event.button !== 0 || event.pointerType !== 'mouse' || event.shiftKey) return;
  const el = event.target as Element;
  const { clientX: x, clientY: y, pointerId } = event;
  const note = el.closest<HTMLElement>('[data-graph-note]');
  const source = el.closest<HTMLElement>('[data-graph-source]');
  const grip = el.closest('.kb-reply-grip');
  const selection = window.getSelection();
  let item: GraphAttachment;
  if (source?.dataset.graphSource) {
    item = { kind: 'source', id: source.dataset.graphSource, title: source.querySelector('button')!.title };
  } else if (note) {
    const title = note.querySelector('strong, span')!.textContent || t('我的笔记');
    item = { kind: 'pin', title, pin: { text: title, noteId: Number(note.dataset.graphNote) } };
  } else {
    const bubble = grip ? grip.closest('.um-native-chat-bubble')?.querySelector<HTMLElement>('[data-message-key]')
      : el.closest<HTMLElement>('[data-message-key], [data-graph-chunk]');
    if (!bubble || bubble.dataset.nativeMessage === 'user' || (!grip && (!selection || selection.isCollapsed || !bubble.contains(selection.anchorNode) ||
      !bubble.contains(selection.focusNode) || !Array.from(selection.getRangeAt(0).getClientRects()).some(r =>
        x >= r.left && x <= r.right && y >= r.top && y <= r.bottom)))) return;
    const text = (grip ? bubble.innerText : selection!.toString()).trim();
    if (!text) return;
    const { sourceId, messageKey } = bubble.dataset;
    item = { kind: 'pin', title: text, pin: sourceId
      ? sourcePin(bubble, text)
      : { text, conversationId: bubble.closest('#sidebar-panel-studio') ? undefined : conversationId, messageKey } };
  }
  event.preventDefault();
  const controller = new AbortController();
  const { signal } = controller;
  let target: HTMLElement | null = null;
  let label: HTMLElement | undefined;
  function move(e: PointerEvent) {
    if (e.pointerId !== pointerId) return;
    if (!label) {
      if (Math.hypot(e.clientX - x, e.clientY - y) < 5) return;
      pane.setPointerCapture(pointerId);
      onDrag(item);
      label = document.createElement('div');
      label.className = 'kb-drag-label';
      label.textContent = item.title;
      document.body.append(label);
    }
    label.style.transform = `translate(${e.clientX + 12}px, ${e.clientY + 12}px)`;
    const next = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>(
      '.kb-card[data-materialization-status="ready"], .kb-viewport, [data-reflow-row^="graph:"] button[data-session-open]') ?? null;
    if (next === target) return;
    target?.removeAttribute('data-drop-target');
    target = next;
    if (target) target.dataset.dropTarget = 'true';
  }
  function finish(e: Event) {
    if (signal.aborted || e instanceof PointerEvent && e.pointerId !== pointerId) return;
    controller.abort();
    if (!label) { if (!source && !note && !grip) selection?.removeAllRanges(); return; }
    if (e.type === 'pointerup') move(e as PointerEvent);
    if (pane.hasPointerCapture(pointerId)) pane.releasePointerCapture(pointerId);
    target?.removeAttribute('data-drop-target');
    label.remove();
    onDrag();
    if (target && e.type === 'pointerup') drop(item, target, e as PointerEvent);
  }
  window.addEventListener('pointermove', move, { signal });
  window.addEventListener('pointerup', finish, { signal });
  window.addEventListener('pointercancel', finish, { signal });
  window.addEventListener('blur', finish, { signal });
  window.addEventListener('keydown', e => { if (e.key === 'Escape') finish(e); }, { signal });
  return () => finish(new Event('cancel'));
}

const pinKey = (userId: number | undefined, projectId: number | undefined, buildId: string, id: number) =>
  ['graph-excerpt', userId, projectId, buildId, id].join(':');

export function saveGraphExcerpt(userId: number | undefined, projectId: number | undefined, buildId: string, id: number, pin: GraphExcerpt) {
  const key = pinKey(userId, projectId, buildId, id);
  const previous = graphExcerpts(key).filter(item => pin.noteId ? item.noteId !== pin.noteId :
    item.text !== pin.text || item.conversationId !== pin.conversationId || item.messageKey !== pin.messageKey ||
    item.source?.sourceId !== pin.source?.sourceId || item.source?.chunkId !== pin.source?.chunkId);
  const next = [pin, ...previous];
  sessionStorage.setItem(key, JSON.stringify(next));
  return next;
}

function graphExcerpts(key: string): GraphExcerpt[] {
  const raw = sessionStorage.getItem(key);
  if (!raw) return [];
  if (raw.startsWith('[{"text":')) {
    try { return JSON.parse(raw); } catch { /* legacy plain text */ }
  }
  return [{ text: raw }];
}

type NotePosition = { x: number; y: number };
type NoteMove = { key: string; position?: NotePosition };
export type GraphQuestion = { text: string; understood?: boolean };
export type BlockLinks = {
  active: boolean;
  compact: boolean;
  onActivate: () => void;
  onSourceHover: (source?: { id: string; block: number }) => void;
  linked?: ProjectSourceSummary;
  sourceMoved: boolean;
  onUnlink: () => void;
  onLinkMore: (source: ProjectSourceSummary) => void;
  linking: boolean;
  pins: GraphExcerpt[];
  onUnpin: (pin: GraphExcerpt) => void;
  questionsOnly: boolean;
  questions: GraphQuestion[];
  reviewIndex?: number;
  onToggleQuestion: (question: GraphQuestion) => void;
};
export type RenderRelated = (id: number, links: BlockLinks) => ReactNode;

export function sourceAnchor(item: SourceAlignmentItem): SourceAnchor {
  return { sourceId: item.project_source_id, blockId: item.block, chunkId: item.source_chunk_id ?? undefined, quote: item.excerpt_quote };
}

export function useGraphLinks(tree: KnowledgeTreeBuildDetail, selectedSource?: string) {
  const buildId = tree.id;
  const userId = useAuthStore(state => state.user?.id);
  const context = useContext(WorkbenchCitationContext);
  const projectId = context?.projectId;
  const [pins, setPins] = useState<Record<number, GraphExcerpt[]>>(() => context ? Object.fromEntries(
    tree.blocks.map(block => [block.id, graphExcerpts(pinKey(userId, projectId, buildId, block.id))])) : {});
  const key = ['graph-sources', userId, context?.projectId, buildId].join(':');
  const [links, setLinks] = useState<Record<number, string>>(() => context ? JSON.parse(sessionStorage.getItem(key) || '{}') : {});
  const questionKey = ['graph-questions', userId, context?.projectId, buildId].join(':');
  const [questions, setQuestions] = useState<Record<number, GraphQuestion[]>>(() => context
    ? JSON.parse(sessionStorage.getItem(questionKey) || '{}', (key, value) =>
      typeof value === 'string' && key !== 'text' ? { text: value } : value) : {});
  const layoutKey = ['graph-note-layout', userId, context?.projectId, buildId].join(':');
  const [positions, setPositions] = useState<Record<string, NotePosition>>(() =>
    context ? JSON.parse(localStorage.getItem(layoutKey) || '{}') : {});
  const undo = useRef<NoteMove[][]>([]);
  const redo = useRef<NoteMove[][]>([]);
  function applyMoves(moves: NoteMove[], history = undo) {
    history.current.push(moves.map(({ key }) => ({ key, position: positions[key] })));
    const next = { ...positions };
    for (const { key, position } of moves) {
      if (position) next[key] = position;
      else delete next[key];
    }
    saveLayout(next);
  }
  function saveLayout(next: typeof positions) {
    if (Object.keys(next).length) localStorage.setItem(layoutKey, JSON.stringify(next));
    else localStorage.removeItem(layoutKey);
    setPositions(next);
  }
  const [hoverSource, setHoverSource] = useState<{ id: string; block: number }>();
  const sourceId = selectedSource ?? hoverSource?.id;
  const readerSourceId = context?.readerAnchor?.sourceId;
  const onPassages = context?.onPassages;
  const treeSources = useQuery({
    queryKey: ['knowledge-tree-sources', userId, buildId],
    queryFn: ({ signal }) => listTreeSources(buildId, signal),
    enabled: !!sourceId || !!readerSourceId,
    staleTime: 60_000,
  });
  const passages = useMemo(() => {
    const bySource = new Map<string, GraphPassage[]>();
    const seen = new Set<string>();
    const titles = new Map(tree.blocks.map(block => [block.id, block.short_title]));
    function add(blockId: number, anchor: SourceAnchor) {
      const key = [anchor.sourceId, blockId, anchor.chunkId, anchor.quote?.trim()].join(':');
      if (seen.has(key)) return;
      seen.add(key);
      const group = bySource.get(anchor.sourceId) ?? [];
      group.push({ ...anchor, blockId, blockTitle: titles.get(blockId) ?? '' });
      bySource.set(anchor.sourceId, group);
    }
    for (const block of tree.blocks) {
      for (const pin of pins[block.id] ?? []) if (pin.source) add(block.id, pin.source);
    }
    for (const source of treeSources.data?.sources ?? []) {
      for (const item of source.alignments) add(item.block, sourceAnchor(item));
    }
    return bySource;
  }, [treeSources.data, tree.blocks, pins]);
  useEffect(() => {
    if (!readerSourceId || !onPassages) return;
    onPassages(passages.get(readerSourceId) ?? []);
    return () => onPassages([]);
  }, [readerSourceId, onPassages, passages]);
  const sourceAnchors = sourceId ? passages.get(sourceId) : undefined;
  const sourceBlocks = useMemo(() => {
    if (!sourceId) return [];
    const aligned = new Set(sourceAnchors?.map(item => item.blockId));
    return tree.blocks.filter(({ id }) => links[id] === sourceId || aligned.has(id)).map(block => block.id);
  }, [sourceId, sourceAnchors, tree.blocks, links]);
  const sources = context?.projectSources?.filter(source => source.status === 'ready') ?? [];
  return {
    sources, questions, pins, conversationId: context?.conversationId,
    addPin(id: number, pin: GraphExcerpt) {
      const next = saveGraphExcerpt(userId, projectId, buildId, id, pin);
      setPins(prev => ({ ...prev, [id]: next }));
    },
    removePin(id: number, pin: GraphExcerpt) {
      const next = pins[id].filter(item => item !== pin);
      const key = pinKey(userId, projectId, buildId, id);
      if (next.length) sessionStorage.setItem(key, JSON.stringify(next));
      else sessionStorage.removeItem(key);
      setPins(prev => ({ ...prev, [id]: next }));
    },
    setHoverSource, hoverSource, positions,
    resetPositions() {
      undo.current.length = 0;
      redo.current.length = 0;
      saveLayout({});
    },
    savePosition(key: string, position: NotePosition) {
      redo.current.length = 0;
      applyMoves([{ key, position }]);
    },
    resetWire(keys: string[]) {
      const moves = keys.filter(key => positions[key]).map(key => ({ key }));
      if (!moves.length) return;
      redo.current.length = 0;
      applyMoves(moves);
    },
    restoreMove(direction: 'undo' | 'redo') {
      const [from, to] = direction === 'undo' ? [undo, redo] : [redo, undo];
      const moves = from.current.pop();
      if (!moves) return false;
      applyMoves(moves, to);
      return true;
    },
    sourceBlocks, sourceAnchors, treeSources,
    highlights: (id: number) => sourceBlocks.includes(id) || (!selectedSource && hoverSource?.block === id),
    saveQuestions(id: number, pending: GraphQuestion[], from?: number) {
      const next = { ...questions, [id]: pending };
      if (from !== undefined) next[from] = questions[from].filter(q => q.text !== pending[0].text);
      sessionStorage.setItem(questionKey, JSON.stringify(next));
      setQuestions(next);
    },
    linked: (id: number) => links[id] ? sources.find(item => item.id === links[id]) : undefined,
    sourceMoved: (id: number) => links[id] === '',
    link(id: number, sourceId?: string, from?: number) {
      const next = { ...links };
      if (from !== undefined) {
        if (links[from]) delete next[from];
        else next[from] = ''; // Hide the moved card locally, keeping its original source alignment.
      }
      if (sourceId) next[id] = sourceId;
      else delete next[id];
      sessionStorage.setItem(key, JSON.stringify(next));
      setLinks(next);
    },
  };
}

export function graphMessageNotes(messages: Message[]) {
  const recent = [...messages].reverse().filter(message => !message.streaming);
  const visuals = recent.flatMap(({ metadata, toolStep }) => [
    ...(Array.isArray(metadata?.dsh_cards) ? metadata.dsh_cards : []),
    ...(metadata?.all_visuals ?? (metadata?.visual ? [metadata.visual] : [])),
    ...(toolStep?.visuals ?? (toolStep?.visual ? [toolStep.visual] : [])),
  ] as VisualData[]);
  const experiment = visuals.find(item => item?.type === 'learning_experiment' || item?.type === 'function_graph');
  const quiz = visuals.find(item => item?.type === 'practice_quiz');
  const note = recent.flatMap(({ metadata }) => Array.isArray(metadata?.note_sources) ? metadata.note_sources : [])
    .find(item => Number.isInteger(item?.note_id) && typeof item.excerpt === 'string');
  const reply = recent.find(item => item.role === 'assistant' && !item.toolStep && item.content.trim())?.content;
  return { experiment, quiz, note, reply };
}
