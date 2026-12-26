import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { InlineUndoBar } from '@/components/ui/inline-undo-bar';
import { InlineSourcePeekPopover } from '@/components/workbench/InlineSourcePeekPopover';
import { captureRectsByKey, playFlipFromSnapshot } from '@/lib/motion';
import {
  attachBlockResource,
  attachBlockResourceToProject,
  autoDiscoverBlockResources,
  deleteBlockResource,
  getBlockResources,
  resolvePublicAssetLink,
  updateBlockResource,
  voteBlockResource,
} from '@/lib/knowledgeBuilderApi';
import type {
  AssetSourceKind,
  AssetTrack,
  BlockResourceItem,
  BlockResourcePayload,
  BlockResourcesResponse,
  BlockResourceUpdatePayload,
  KnowledgeTreeBuildDetail,
  LearningBlock,
  BlockSourceCitation,
  SourceAlignmentItem,
  TreeAtomPoint,
} from '@/types/knowledgeBuilder';
import type { ProjectSourceSummary, SourceAnchor } from '@/types/workbench';
import { useAuthStore } from '@/store/useAuthStore';
import { t } from '@/i18n';

interface Props {
  open: boolean;
  tree: KnowledgeTreeBuildDetail;
  block: LearningBlock;
  atoms: TreeAtomPoint[];
  activeAtom?: TreeAtomPoint;
  taskProjectId: number | null;
  projectSources?: readonly ProjectSourceSummary[];
  conversationId?: string;
  onOpenSource?: (anchor: SourceAnchor) => void;
  onClose: () => void;
  onChanged: () => void;
}

const roleLabels: Record<string, string> = {
  series_episode: '系列主线讲次',
  concept_intuition: '概念直觉',
  core_derivation: '核心推导',
  worked_example: '例题实战',
  wiki_reference: '权威词条定义',
  primary_textbook: '主讲教材',
  official_syllabus: '权威考纲',
  video_lecture: '精讲视频',
};

function errorMessage(error: unknown): string {
  const data = (error as { response?: { data?: unknown } })?.response?.data;
  if (typeof data === 'string') return data;
  if (Array.isArray(data)) return data.join('；');
  if (data && typeof data === 'object') return Object.values(data).flat().join('；');
  return error instanceof Error ? error.message : '请求失败，请稍后重试。';
}

function resourceTrack(resource: BlockResourceItem): AssetTrack {
  return resource.asset_track ?? (resource.source_kind === 'course' ? 'spine' : resource.source_kind === 'wikipedia' ? 'wiki' : 'spotlight');
}

export function BlockSourcePeekButton({ citation, summary, conversationId, onOpenSource }: {
  citation: BlockSourceCitation | SourceAlignmentItem;
  summary?: ProjectSourceSummary;
  conversationId?: string;
  onOpenSource?: (anchor: SourceAnchor) => void;
}) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const id = useId();
  const isAlignment = 'source_title' in citation;
  const sourceTitle = isAlignment ? citation.source_title : citation.title;
  const quote = isAlignment ? citation.excerpt_quote : citation.quote;

  return <>
    <Button ref={triggerRef} type="button" size="sm" variant="outline" className="h-6 px-2 text-xs"
      aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? id : undefined}
      onClick={() => setOpen(value => !value)}>
      {t('查看原文切片')}
    </Button>
    {open && <InlineSourcePeekPopover
      id={id}
      triggerRef={triggerRef}
      projectId={summary?.project_id}
      anchor={{ sourceId: citation.project_source_id || '', chunkId: citation.source_chunk_id ?? undefined, quote }}
      summary={summary}
      conversationId={conversationId}
      sourceTitle={sourceTitle}
      locatorLabel={citation.locator || citation.heading_path || citation.section_title}
      excerpt={citation.full_excerpt || quote}
      onClose={() => setOpen(false)}
      onExpand={summary && onOpenSource}
    />}
  </>;
}

export function BlockResourceDrawer({
  open,
  tree,
  block,
  atoms,
  activeAtom,
  taskProjectId,
  projectSources,
  conversationId,
  onOpenSource,
  onClose,
  onChanged,
}: Props) {
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const drawerKey = ['knowledge-block-resources-full', userId, tree.id, block.id];
  const fastKey = ['knowledge-block-resources', userId, tree.id, block.id];
  const resourcesQuery = useQuery({
    queryKey: drawerKey,
    enabled: open,
    queryFn: () => getBlockResources(tree.id, block.id, undefined, { includeCandidates: true }),
  });

  const [query, setQuery] = useState(`${tree.subject} ${activeAtom?.name ?? block.short_title}`);
  const [url, setUrl] = useState('');
  const [atomId, setAtomId] = useState(activeAtom ? String(activeAtom.id) : '');
  const [assetTrack, setAssetTrack] = useState<AssetTrack>('spotlight');
  const [locator, setLocator] = useState('');
  const [saveToLibrary, setSaveToLibrary] = useState(false);
  const [searchResults, setSearchResults] = useState<BlockResourcesResponse | null>(null);
  const [searched, setSearched] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [pendingDeletes, setPendingDeletes] = useState<Record<number, BlockResourceItem>>({});
  const [flushingIds, setFlushingIds] = useState<Set<number>>(new Set());
  const resourcesListRef = useRef<HTMLDivElement>(null);
  const flipSnapshotRef = useRef<Map<string, DOMRect> | null>(null);
  const pendingTimersRef = useRef<Map<number, { timerId: number; treeId: string; blockId: number }>>(new Map());
  const mountedRef = useRef(true);
  const onChangedRef = useRef(onChanged);
  useLayoutEffect(() => { onChangedRef.current = onChanged; });
  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);

  const onError = useCallback((err: unknown) => setError(errorMessage(err)), []);
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: drawerKey });
    void queryClient.invalidateQueries({ queryKey: fastKey });
    onChanged();
  };

  const commitDelete = useCallback((id: number, captureFlip = true) => {
    const meta = pendingTimersRef.current.get(id);
    if (!meta) return;
    pendingTimersRef.current.delete(id);
    window.clearTimeout(meta.timerId);

    if (mountedRef.current) {
      if (captureFlip) {
        flipSnapshotRef.current = captureRectsByKey(resourcesListRef.current, '[data-resource-row-id]', 'data-resource-row-id');
      }
      setPendingDeletes(prev => {
        if (!(id in prev)) return prev;
        const next = { ...prev };
        delete next[id];
        return next;
      });
      setFlushingIds(prev => {
        const next = new Set(prev);
        next.add(id);
        return next;
      });
    }

    const fullKey = ['knowledge-block-resources-full', userId, meta.treeId, meta.blockId];
    const quickKey = ['knowledge-block-resources', userId, meta.treeId, meta.blockId];

    void deleteBlockResource(meta.treeId, meta.blockId, id)
      .then(() => {
        queryClient.setQueryData<BlockResourcesResponse | undefined>(fullKey, old => (
          old ? { ...old, resources: old.resources.filter(r => r.id !== id) } : old
        ));
        void queryClient.invalidateQueries({ queryKey: fullKey });
        void queryClient.invalidateQueries({ queryKey: quickKey });
        onChangedRef.current();
        if (mountedRef.current) {
          setFlushingIds(prev => {
            if (!prev.has(id)) return prev;
            const next = new Set(prev);
            next.delete(id);
            return next;
          });
        }
      })
      .catch(err => {
        if (mountedRef.current) {
          setFlushingIds(prev => {
            if (!prev.has(id)) return prev;
            const next = new Set(prev);
            next.delete(id);
            return next;
          });
          onError(err);
        } else {
          void queryClient.invalidateQueries({ queryKey: fullKey });
        }
      });
  }, [onError, queryClient, userId]);

  const flushAllPendingDeletes = useCallback(() => {
    const ids = Array.from(pendingTimersRef.current.keys());
    for (const id of ids) {
      commitDelete(id, false);
    }
  }, [commitDelete]);

  const scheduleDelete = useCallback((resource: BlockResourceItem) => {
    if (pendingTimersRef.current.has(resource.id)) return;
    setError('');
    flipSnapshotRef.current = captureRectsByKey(resourcesListRef.current, '[data-resource-row-id]', 'data-resource-row-id');
    const timerId = window.setTimeout(() => {
      commitDelete(resource.id, true);
    }, 4500);
    pendingTimersRef.current.set(resource.id, { timerId, treeId: tree.id, blockId: block.id });
    setPendingDeletes(prev => ({ ...prev, [resource.id]: resource }));
  }, [block.id, commitDelete, tree.id]);

  const undoDelete = useCallback((id: number) => {
    const meta = pendingTimersRef.current.get(id);
    if (meta) {
      window.clearTimeout(meta.timerId);
      pendingTimersRef.current.delete(id);
    }
    flipSnapshotRef.current = captureRectsByKey(resourcesListRef.current, '[data-resource-row-id]', 'data-resource-row-id');
    setPendingDeletes(prev => {
      if (!(id in prev)) return prev;
      const next = { ...prev };
      delete next[id];
      return next;
    });
  }, []);

  useEffect(() => {
    if (!open) {
      flushAllPendingDeletes();
    }
  }, [open, flushAllPendingDeletes]);

  useEffect(() => {
    return () => {
      flushAllPendingDeletes();
    };
  }, [tree.id, block.id, flushAllPendingDeletes]);

  const attach = useMutation({
    mutationFn: (payload: BlockResourcePayload) => attachBlockResource(tree.id, block.id, payload),
    onSuccess: () => { setUrl(''); setNotice('已挂载资源到本知识块。'); refresh(); },
    onError,
  });
  const update = useMutation({
    mutationFn: (payload: BlockResourceUpdatePayload) => updateBlockResource(tree.id, block.id, payload),
    onSuccess: refresh,
    onError,
  });
  const voteMutation = useMutation({
    mutationFn: ({ resourceId, vote }: { resourceId: number; vote: 1 | -1 | 0 }) =>
      voteBlockResource(tree.id, block.id, resourceId, vote),
    onSuccess: refresh,
    onError,
  });
  const search = useMutation({
    mutationFn: () => getBlockResources(tree.id, block.id, query),
    onSuccess: data => { setSearchResults(data); setSearched(true); },
    onError,
  });
  const blockDiscover = useMutation({
    mutationFn: () => autoDiscoverBlockResources(tree.id, block.id, activeAtom?.id),
    onSuccess: data => {
      setNotice(data.mounted_count > 0 ? `已为当前知识块补充挂载 ${data.mounted_count} 条兜底外部资源。` : '暂未发现更高分的新增外部资源，可直接粘贴链接补充。');
      refresh();
    },
    onError,
  });
  const useResource = useMutation({
    mutationFn: (id: number) => attachBlockResourceToProject(tree.id, block.id, taskProjectId!, id),
    onSuccess: data => { setNotice(data.notice); refresh(); },
    onError,
  });

  const busy = attach.isPending || update.isPending || flushingIds.size > 0 || search.isPending || blockDiscover.isPending || useResource.isPending || voteMutation.isPending;
  const candidateData = searchResults ?? resourcesQuery.data;
  const isIntl = (candidateData?.region_pref ?? tree.region_pref ?? 'cn') === 'intl';
  const resources = useMemo(
    () => resourcesQuery.data?.resources ?? block.resources ?? [],
    [resourcesQuery.data?.resources, block.resources],
  );
  const visibleResourcesCount = resources.filter(r => !(r.id in pendingDeletes) && !flushingIds.has(r.id)).length;
  const alignments = resourcesQuery.data?.source_alignments ?? [];

  useLayoutEffect(() => {
    const snapshot = flipSnapshotRef.current;
    if (!snapshot) return;
    flipSnapshotRef.current = null;
    playFlipFromSnapshot(resourcesListRef.current, '[data-resource-row-id]', 'data-resource-row-id', snapshot);
  }, [pendingDeletes, flushingIds, resources]);

  const sourceLabels: Record<AssetSourceKind, string> = {
    course: '站内课程',
    library: '个人资料快照',
    web: '公开网页',
    bilibili: 'B站',
    github: '开源讲义仓库',
    wikipedia: isIntl ? 'Wikipedia' : 'OI-Wiki / 开源学科词条',
    youtube: isIntl ? 'YouTube / OCW' : '公开视频',
  };
  const trackLabels: Record<AssetTrack, string> = {
    spine: '🎬 主线配套课',
    spotlight: '🌟 单点神作',
    wiki: isIntl ? '📖 Wikipedia 词条' : '📖 专业开源 Wiki 词条',
  };

  const mountWeb = (link: string) => {
    setError('');
    setNotice('');
    attach.mutate({
      url: link.trim(),
      asset_track: assetTrack,
      locator: locator.trim(),
      save_to_library: saveToLibrary,
      ...(atomId ? { atom_id: Number(atomId) } : {}),
    });
  };

  const openSource = onOpenSource && ((anchor: SourceAnchor) => {
    flushAllPendingDeletes();
    onClose();
    onOpenSource(anchor);
  });

  return (
    <Dialog open={open} onOpenChange={nextOpen => { if (!nextOpen) { flushAllPendingDeletes(); onClose(); } }}>
      <DialogContent className="sm:max-w-[820px] max-h-[88dvh] overflow-y-auto space-y-4">
        <DialogHeader>
          <DialogTitle>📚 权威出处与延伸资源管理 · {block.short_title}</DialogTitle>
          <DialogDescription>
            {activeAtom ? `当前知识点：${activeAtom.name}` : '查看主线原文切片、管理延伸参考，或按需补充单块外部资源。'}
          </DialogDescription>
        </DialogHeader>

        {notice && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-sm text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-100">{notice}</p>}
        {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50/70 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200">{error}</p>}

        {alignments.length > 0 && (
          <section className="space-y-2">
            <h3 className="font-semibold text-sm">🧭 本块已对齐主线出处（{alignments.length}）</h3>
            <div className="space-y-2">
              {alignments.map(item => {
                const href = item.source_url ? resolvePublicAssetLink(item.source_url, item.locator) : undefined;
                const summary = projectSources?.find(source => source.id === item.project_source_id);
                return (
                  <article key={item.id} className="rounded-lg border bg-card p-3 space-y-1.5 text-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <strong>{item.source_title}</strong>
                      {item.locator && <span className="kb-badge kb-resource-locator">{item.locator}</span>}
                      <span className="kb-badge">{roleLabels[item.alignment_role] ?? item.alignment_role}</span>
                      {item.atom_name && <span className="kb-badge">{item.atom_name}</span>}
                    </div>
                    <p className="text-xs text-muted-foreground">{item.heading_path || item.section_title}{item.match_reason ? ` · ${item.match_reason}` : ''}</p>
                    {item.excerpt_quote && <p className="text-xs leading-relaxed text-muted-foreground whitespace-pre-wrap">{item.excerpt_quote}</p>}
                    <div className="flex flex-wrap items-center gap-2">
                      <BlockSourcePeekButton citation={item} summary={summary}
                        conversationId={conversationId} onOpenSource={openSource} />
                      {href && (
                        <a href={href} target="_blank" rel="noopener noreferrer" className="text-xs underline underline-offset-4">
                          打开对应分 P / 原文 →
                        </a>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          </section>
        )}

        <section className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-semibold text-sm">🔗 延伸参考资源（{visibleResourcesCount}）</h3>
            <Button size="sm" variant="outline" disabled={busy} onClick={() => { setError(''); setNotice(''); blockDiscover.mutate(); }}>
              {blockDiscover.isPending ? '正在单块兜底搜索…' : '🌐 单块按需补充外部资源'}
            </Button>
          </div>
          {resourcesQuery.isLoading && <p className="text-sm text-muted-foreground">正在读取资源…</p>}
          {visibleResourcesCount === 0 && Object.keys(pendingDeletes).length === 0 && !resourcesQuery.isLoading && (
            <p className="text-sm text-muted-foreground">当前知识块暂未挂载延伸参考。</p>
          )}
          <div ref={resourcesListRef} className="space-y-2">
            {resources.map(resource => {
              if (flushingIds.has(resource.id)) return null;
              if (pendingDeletes[resource.id]) {
                return (
                  <div key={resource.id} data-resource-row-id={String(resource.id)}>
                    <InlineUndoBar
                      message={`已移除「${resource.title}」`}
                      durationMs={4500}
                      onUndo={() => undoDelete(resource.id)}
                      onDismiss={() => commitDelete(resource.id, true)}
                    />
                  </div>
                );
              }
              const track = resourceTrack(resource);
              const href = resource.source_kind === 'course' && resource.course_id
                ? `/course/${resource.course_id}`
                : resolvePublicAssetLink(resource.url, resource.locator);
              return (
                <article key={resource.id} data-resource-row-id={String(resource.id)} className="kb-study-resource space-y-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <a href={href} target="_blank" rel="noopener noreferrer" className="font-semibold underline">{resource.title}</a>
                    <span className="kb-badge">{sourceLabels[resource.source_kind]}</span>
                    {resource.locator && <span className="kb-badge kb-resource-locator">{resource.locator}</span>}
                    {resource.origin === 'auto' && <span className="kb-badge">AI 自动挂载</span>}
                  </div>
                  {resource.excerpt && <p className="text-xs text-muted-foreground whitespace-pre-wrap">{resource.excerpt}</p>}
                  <div className="flex flex-wrap items-center gap-2">
                    {taskProjectId !== null && (
                      <Button size="sm" variant="outline" disabled={busy} onClick={() => { setError(''); useResource.mutate(resource.id); }}>
                        用于当前小宇项目
                      </Button>
                    )}
                    <Button size="sm" variant={resource.user_vote === 1 ? 'default' : 'outline'} disabled={busy} onClick={() => voteMutation.mutate({ resourceId: resource.id, vote: resource.user_vote === 1 ? 0 : 1 })}>
                      👍 {resource.upvotes ?? 0}
                    </Button>
                    <Button size="sm" variant={resource.user_vote === -1 ? 'default' : 'outline'} disabled={busy} onClick={() => voteMutation.mutate({ resourceId: resource.id, vote: resource.user_vote === -1 ? 0 : -1 })}>
                      👎 {resource.downvotes ?? 0}
                    </Button>
                    <select className="kb-study-select" aria-label={`${resource.title}的资源轨道`} value={track} disabled={busy} onChange={e => update.mutate({ resource_id: resource.id, asset_track: e.target.value as AssetTrack })}>
                      <option value="spine">主线</option>
                      <option value="spotlight">神作</option>
                      <option value="wiki">{trackLabels.wiki}</option>
                    </select>
                    <select className="kb-study-select" aria-label={`${resource.title}绑定的原子知识点`} value={resource.atom ?? ''} disabled={busy} onChange={e => update.mutate({ resource_id: resource.id, atom_id: e.target.value ? Number(e.target.value) : null, step_id: null })}>
                      <option value="">整个知识块</option>
                      {atoms.map(atom => <option key={atom.id} value={atom.id}>{atom.name}</option>)}
                    </select>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="um-del-surface-btn hover:bg-[var(--um-del-bg-hover)] hover:text-[var(--um-del-fg)]"
                      disabled={busy}
                      onClick={() => scheduleDelete(resource)}
                    >
                      移除
                    </Button>
                  </div>
                </article>
              );
            })}
          </div>
        </section>

        <section className="space-y-3 rounded-xl border bg-muted/20 p-4">
          <h3 className="font-semibold text-sm">➕ 手动补充外部链接或搜索候选</h3>
          <form className="flex flex-wrap gap-2" onSubmit={e => { e.preventDefault(); mountWeb(url); }}>
            <Input className="flex-1 min-w-48" aria-label="公开 HTTPS 链接" type="url" required pattern="https://.*" value={url} maxLength={1000} placeholder="https://www.bilibili.com/video/BV…" onChange={e => setUrl(e.target.value)} />
            <Input className="w-40" aria-label="资源定位符" value={locator} maxLength={120} placeholder="P3 · 05:20" onChange={e => setLocator(e.target.value)} />
            <Button disabled={busy || !url.trim()}>{attach.isPending ? '挂载中…' : '挂载链接'}</Button>
          </form>
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <label>轨道 <select className="kb-study-select" value={assetTrack} onChange={e => setAssetTrack(e.target.value as AssetTrack)}>
              <option value="spotlight">🌟 单点神作</option>
              <option value="spine">🎬 主线配套</option>
              <option value="wiki">{trackLabels.wiki}</option>
            </select></label>
            <label>知识点 <select className="kb-study-select" value={atomId} onChange={e => setAtomId(e.target.value)}>
              <option value="">自动匹配</option>
              {atoms.map(atom => <option key={atom.id} value={atom.id}>{atom.name}</option>)}
            </select></label>
            <label className="flex items-center gap-1.5"><input type="checkbox" checked={saveToLibrary} onChange={e => setSaveToLibrary(e.target.checked)} />同时存入个人资料库</label>
          </div>

          <details className="pt-1">
            <summary className="cursor-pointer text-xs font-medium text-muted-foreground">展开联网搜索 / 站内与词条候选</summary>
            <div className="mt-3 space-y-3">
              <form className="flex gap-2" onSubmit={e => { e.preventDefault(); setError(''); search.mutate(); }}>
                <Input aria-label="资源搜索词" value={query} maxLength={300} onChange={e => setQuery(e.target.value)} />
                <Button size="sm" disabled={busy}>{search.isPending ? '搜索中…' : t('联网搜索')}</Button>
              </form>
              {searched && searchResults?.web_candidates.length === 0 && <p className="text-xs text-muted-foreground">未找到匹配的公开 HTTPS 候选，可调整搜索词。</p>}
              {searchResults?.web_candidates.map(candidate => (
                <article key={candidate.url} className="rounded-lg border bg-card p-2.5 text-xs space-y-1">
                  <a href={resolvePublicAssetLink(candidate.url)} target="_blank" rel="noopener noreferrer" className="font-medium underline">{candidate.title}</a>
                  <p className="text-muted-foreground">{candidate.summary}</p>
                  <Button size="sm" variant="outline" disabled={busy} onClick={() => mountWeb(candidate.url)}>挂载到本块</Button>
                </article>
              ))}
              {(candidateData?.internal_candidates?.length ?? 0) > 0 && (
                <div className="space-y-1.5">
                  <p className="text-xs font-medium">站内课程与个人资料</p>
                  {candidateData?.internal_candidates.map((candidate, idx) => (
                    <div key={idx} className="flex items-center justify-between gap-2 rounded-lg border bg-card p-2 text-xs">
                      <span>{candidate.title} ({sourceLabels[candidate.source_kind]})</span>
                      <Button size="sm" variant="outline" disabled={busy} onClick={() => attach.mutate({ ...(candidate.course_id ? { course_id: candidate.course_id } : { library_resource_id: candidate.library_resource_id }), atom_id: candidate.atom_id, step_id: candidate.step_id })}>挂载</Button>
                    </div>
                  ))}
                </div>
              )}
              {(candidateData?.wiki_candidates?.length ?? 0) > 0 && (
                <div className="space-y-1.5">
                  <p className="text-xs font-medium">{trackLabels.wiki}推荐</p>
                  {candidateData?.wiki_candidates?.slice(0, 4).map(candidate => (
                    <div key={candidate.url} className="flex items-center justify-between gap-2 rounded-lg border bg-card p-2 text-xs">
                      <a href={resolvePublicAssetLink(candidate.url, candidate.locator)} target="_blank" rel="noopener noreferrer" className="underline">{candidate.title}</a>
                      <Button size="sm" variant="outline" disabled={busy} onClick={() => attach.mutate({ url: candidate.url, asset_track: 'wiki', pedagogical_role: candidate.pedagogical_role, locator: candidate.locator, ...(atomId ? { atom_id: Number(atomId) } : {}) })}>挂载</Button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </details>
        </section>
      </DialogContent>
    </Dialog>
  );
}
