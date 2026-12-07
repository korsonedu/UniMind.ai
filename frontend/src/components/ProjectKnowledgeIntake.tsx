import { useId, useState } from 'react';
import { TreeStructure } from '@phosphor-icons/react';
import { KnowledgeIntakeWizard } from '@/components/KnowledgeIntakeWizard';
import { KnowledgeBuildProgress } from '@/components/KnowledgeBuildProgress';
import { t, useLocale } from '@/i18n';
import type { ProjectLearning } from '@/lib/projectLearning';
import { isBuildingMotherTree, isStoppedMotherTree, type useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import { BUILD_ARCHETYPE_LABELS, BUILD_STOP_LABELS, isBuildArchetype, type BuildArchetype, type RequirementsDraft } from '@/types/knowledgeBuilder';
import type { MotherTreeTrackPreference, ProjectMotherTreeSummary } from '@/types/motherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

interface ProjectKnowledgeIntakeProps {
  project: ProjectLearning;
  motherTrees: ReturnType<typeof useWorkbenchMotherTrees>;
  selected: readonly ProjectSourceSummary[];
  onOpenSources?: () => void;
  initialBuild?: ProjectMotherTreeSummary;
  trackedBuildId?: string;
  onStartBuild?: (buildId: string) => void;
  onRebuild?: (build: ProjectMotherTreeSummary) => void;
}

const trackLabels: Record<MotherTreeTrackPreference, string> = {
  auto: '自动（推荐）',
  fast: '快速通道',
  full: '完整母树',
};

export function ProjectKnowledgeIntake({
  project, motherTrees, selected, onOpenSources, initialBuild, trackedBuildId, onStartBuild, onRebuild,
}: ProjectKnowledgeIntakeProps) {
  useLocale();
  const id = useId();
  const [draft, setDraft] = useState<string>();
  const [track, setTrack] = useState<MotherTreeTrackPreference>('auto');
  const [archetype, setArchetype] = useState<BuildArchetype>('auto');
  const initialSubject = (initialBuild?.subject ?? project.name).trim().slice(0, 200);
  const subject = draft ?? initialSubject;
  const trimmedSubject = subject.trim();
  const savedRequirements = initialBuild?.requirements;
  const initialRequirements = trimmedSubject === initialSubject && savedRequirements && Object.keys(savedRequirements).length
    ? savedRequirements : undefined;
  const { list, hasActiveBuilds, pollError, create, resume, cancel } = motherTrees;
  const active = list.data?.find(isBuildingMotherTree);
  const trackedBuild = trackedBuildId ? list.data?.find(tree => tree.id === trackedBuildId) : initialBuild;
  const candidate = trackedBuildId || initialBuild
    ? trackedBuild : list.data?.find(isStoppedMotherTree);
  const stopped = !active && candidate && isStoppedMotherTree(candidate) ? candidate : undefined;
  const busy = hasActiveBuilds || create.isPending || resume.isPending || cancel.isPending;
  const cancellable = active ?? (stopped?.status === 'PAUSED' ? stopped : undefined);
  const sourceIds = selected.map(source => source.id);
  const words = selected.reduce((total, source) => total + source.word_count, 0);
  const units = selected.reduce((total, source) => total + source.unit_count, 0);
  const hasUnreadableSource = selected.some(source => source.build_chunk_count === 0);
  const readableChunks = selected.reduce((total, source) => total + (source.build_chunk_count ?? source.unit_count), 0);
  const readableChars = selected.reduce((total, source) => total + (source.build_char_count ?? source.word_count), 0);
  const recommendation = !selected.length ? '将按通用主题构建'
    : selected.length <= 2 && readableChunks <= 30 && readableChars <= 25_000
      ? '推荐快速通道' : '推荐完整母树';
  const heading = t('让我们一起来构建一个知识图谱');
  const description = t('输入学习主题，或添加课件、视频和笔记作为构建资料。');
  const status = active ? t(active.status === 'PENDING' ? '等待构建' : '正在构建知识图谱…')
    : create.isPending ? t('正在创建…') : undefined;

  const build = (requirements?: RequirementsDraft) => {
    if (!trimmedSubject || busy || hasUnreadableSource) return;
    const chosenArchetype = archetype === 'auto' && isBuildArchetype(requirements?.recommended_archetype)
      ? requirements.recommended_archetype : archetype;
    create.mutate({
      project_id: project.project_id,
      subject: trimmedSubject,
      source_ids: sourceIds,
      build_track: track,
      archetype: chosenArchetype,
      ...(requirements ? { requirements } : {}),
    }, {
      onSuccess: tree => onStartBuild?.(tree.id),
    });
  };

  return <section className="mx-auto grid w-full max-w-4xl gap-4 rounded-2xl border border-[var(--um-color-border)] bg-[var(--um-color-context)] p-4 text-start sm:p-6" aria-labelledby={`${id}-heading`}>
    <div className="flex items-center gap-2">
      <TreeStructure size={22} weight="duotone" aria-hidden="true" />
      <h2 id={`${id}-heading`} className="text-lg font-semibold">{heading}</h2>
    </div>
    <p className="um-wb-muted">{description}</p>
    <header className="grid gap-3 border-b pb-4 text-start">
      <button type="button" className="um-agent-button um-agent-button-primary justify-self-start"
        disabled={!trimmedSubject || busy || hasUnreadableSource} onClick={() => build()}>
        {t('跳过问答，直接默认构建')}
      </button>
      <label className="grid gap-1 text-sm">
        {t('学习主题')}
        <input className="um-wb-studio-input" value={subject} maxLength={200} disabled={busy}
          onChange={event => setDraft(event.target.value)} />
      </label>
      <div className="um-wb-studio-tools">
        <p className="um-wb-muted">{t('已选 {0} 份就绪资料 · {1} 字 · {2} 个内容单元', {
          0: selected.length, 1: words.toLocaleString(), 2: units.toLocaleString(),
        })}</p>
        {onOpenSources && <button type="button" className="um-agent-button" onClick={onOpenSources}>
          {t(selected.length ? '管理资料' : '添加资料')}
        </button>}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1 text-sm">
          {t('构建通道')}
          <select className="um-wb-studio-input" value={track} disabled={busy}
            onChange={event => setTrack(event.target.value as MotherTreeTrackPreference)}>
            {Object.entries(trackLabels).map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-sm">
          {t('学科结构范式')}
          <select className="um-wb-studio-input" value={archetype} disabled={busy}
            onChange={event => setArchetype(event.target.value as BuildArchetype)}>
            {Object.entries(BUILD_ARCHETYPE_LABELS).map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)}
          </select>
        </label>
      </div>
      {hasUnreadableSource
        ? <p className="um-wb-error" role="alert">{t('部分资料没有可读取正文，请取消勾选后再构建。')}</p>
        : <p className="um-wb-muted">{t(recommendation)}</p>}
    </header>
    {status && <p role="status" className="um-wb-muted">{status}</p>}
    {active && <KnowledgeBuildProgress build={active} />}
    {cancellable && <button type="button" className="um-agent-button justify-self-start"
      disabled={cancel.isPending || resume.isPending} onClick={() => cancel.mutate(cancellable.id)}>
      {t('取消构建')}
    </button>}
    {pollError && hasActiveBuilds && <p role="status" className="um-wb-muted">
      {t('暂时无法更新构建进度，正在等待下次查询。')}
    </p>}
    {stopped && <div className="grid gap-2">
      {stopped.status === 'FAILED'
        ? <p role="alert" className="um-wb-error">{stopped.error_message || t('知识母树构建失败')}</p>
        : <p role="status" className="um-wb-muted">{t(BUILD_STOP_LABELS.get(stopped.stop_reason ?? '')
          ?? (stopped.status === 'PAUSED' ? '构建已暂停' : '构建已取消'))}</p>}
      <KnowledgeBuildProgress build={stopped} />
      <div className="um-wb-studio-tools">
        {stopped.can_resume && <button type="button" className="um-agent-button" disabled={busy}
          onClick={() => resume.mutate(stopped.id, { onSuccess: tree => onStartBuild?.(tree.id) })}>
          {t(resume.isPending ? '正在续建…' : '断点续建')}
        </button>}
        {onRebuild && stopped.id !== initialBuild?.id && <button type="button" className="um-agent-button" disabled={busy}
          onClick={() => onRebuild(stopped)}>{t('补充需求并重建')}</button>}
      </div>
    </div>}
    <KnowledgeIntakeWizard key={trimmedSubject} subject={trimmedSubject} archetype={archetype} building={busy}
      buildDisabled={hasUnreadableSource} projectId={project.project_id} sourceIds={sourceIds}
      initialRequirements={initialRequirements} onBuild={build} />
  </section>;
}
