import { Progress } from './ui/progress';
import { getLocale, t } from '@/i18n';
import type { BuildSummary } from '@/types/knowledgeBuilder';

export function KnowledgeBuildProgress({ build }: { build: BuildSummary }) {
  const { planned_blocks: planned, completed_blocks: completed, last_progress_at: progressedAt } = build;
  if (!planned || completed === undefined) return null;

  return <>
    <Progress className="h-1" value={completed} max={planned} aria-label={t('知识图谱构建进度')} />
    <p className="text-xs">
      {t('已保存 {0} / {1} 个知识块', { 0: completed, 1: planned })}
      {progressedAt && <> · <time dateTime={progressedAt}>
        {t('最近保存 {0}', { 0: new Date(progressedAt).toLocaleString(getLocale(), {
          month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
        }) })}
      </time></>}
    </p>
  </>;
}
