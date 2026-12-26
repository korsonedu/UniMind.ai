import { useMutation, useQueryClient } from '@tanstack/react-query';
import { CircleNotch } from '@phosphor-icons/react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { t, useLocale } from '@/i18n';
import { prioritizeBlock } from '@/lib/knowledgeBuilderApi';
import { queryKeys } from '@/lib/queryKeys';
import type { KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import '@/styles/knowledge-builder.css';

export function ProjectBlockGrowthStatus({ tree }: { tree: KnowledgeTreeBuildDetail }) {
  useLocale();
  const queryClient = useQueryClient();
  const generation = useMutation({
    mutationFn: (blockId: number) => prioritizeBlock(tree.id, blockId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(tree.id) }),
  });

  if (tree.status !== 'STREAMING') return null;
  const growthLabel = t('生成中 {completed}/{planned}', {
    completed: tree.completed_blocks ?? tree.blocks.filter(item => (item.materialization_status ?? 'ready') === 'ready').length,
    planned: tree.planned_blocks ?? tree.blocks.length,
  });

  return <Popover>
    <PopoverTrigger asChild>
      <button type="button" aria-label={growthLabel} title={growthLabel}
        className="um-project-graph-growth inline-flex min-h-8 items-center gap-1.5 whitespace-nowrap text-xs tabular-nums text-muted-foreground hover:text-foreground">
        <CircleNotch size={16} aria-hidden="true" className="motion-safe:animate-spin" />
        <span aria-live="polite">{growthLabel}</span>
      </button>
    </PopoverTrigger>
    <PopoverContent align="start" aria-label={t('图谱生成进度')} className="z-[var(--z-tooltip)] max-w-[calc(100vw-2rem)] rounded-xl p-3">
      <p className="mb-2 text-xs font-semibold">{t('图谱生成进度')}</p>
      <ul className="grid max-h-72 gap-2 overflow-auto text-xs" aria-label={t('图谱生成进度')}>
        {tree.blocks.map(item => {
          const ready = (item.materialization_status ?? 'ready') === 'ready';
          const failed = item.materialization_status === 'failed';
          return <li key={item.id} className="flex items-center justify-between gap-2">
            <span>{item.code} · {item.short_title}</span>
            {failed ? <button type="button" className="shrink-0 underline underline-offset-2"
              aria-label={`${item.code} · ${t('重试生成本块')}`}
              disabled={generation.isPending} onClick={() => generation.mutate(item.id)}>
              {t('重试生成本块')}
            </button> : <span className={ready ? 'shrink-0 text-emerald-700 dark:text-emerald-300' : 'shrink-0 text-muted-foreground'}>
              {t(ready ? '已就绪' : '生成中…')}
            </span>}
          </li>;
        })}
      </ul>
      {generation.isError && <p className="mt-2 text-xs text-destructive" role="alert">{t('优先生成请求失败，请重试。')}</p>}
    </PopoverContent>
  </Popover>;
}
