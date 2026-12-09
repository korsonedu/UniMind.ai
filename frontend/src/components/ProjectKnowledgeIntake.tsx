import { useId, useState } from 'react';
import { CaretDown } from '@phosphor-icons/react';
import { KnowledgeIntakeWizard } from '@/components/KnowledgeIntakeWizard';
import { KnowledgeBuildProgress } from '@/components/KnowledgeBuildProgress';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { t, useLocale } from '@/i18n';
import type { ProjectLearning } from '@/lib/projectLearning';
import { isBuildingMotherTree, isStoppedMotherTree, type useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import { BUILD_STOP_LABELS, isBuildArchetype, type BuildArchetype, type RequirementsDraft } from '@/types/knowledgeBuilder';
import type { MotherTreeTrackPreference, ProjectMotherTreeSummary } from '@/types/motherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

interface ProjectKnowledgeIntakeProps {
  project: ProjectLearning;
  motherTrees: ReturnType<typeof useWorkbenchMotherTrees>;
  selected: readonly ProjectSourceSummary[];
  embedded?: boolean;
  onOpenSources?: () => void;
  initialBuild?: ProjectMotherTreeSummary;
  trackedBuildId?: string;
  onStartBuild?: (buildId: string) => void;
  onRebuild?: (build: ProjectMotherTreeSummary) => void;
}

const trackLabels: Record<MotherTreeTrackPreference, string> = {
  auto: '自动',
  fast: '快速',
  full: '完整',
};

const structureLabels: Record<BuildArchetype, string> = {
  auto: '自动',
  institution_mechanism_theory: '概念与原理',
  formula_derivation_chain: '公式与推导',
  taskflow_diagnostic_tree: '操作步骤',
  case_synthesis_deduction: '案例分析',
};

export function ProjectKnowledgeIntake({
  project, motherTrees, selected, embedded, onOpenSources, initialBuild, trackedBuildId, onStartBuild, onRebuild,
}: ProjectKnowledgeIntakeProps) {
  useLocale();
  const id = useId();
  const [draft, setDraft] = useState<string>();
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [track, setTrack] = useState<MotherTreeTrackPreference>('auto');
  const [archetype, setArchetype] = useState<BuildArchetype>('auto');
  const initialSubject = (initialBuild?.subject ?? project.name).trim().slice(0, 200);
  const subject = embedded ? initialSubject : draft ?? initialSubject;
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
  const hasUnreadableSource = selected.some(source => source.build_chunk_count === 0);
  const heading = t('构建知识图谱');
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
  const skipQuestions = <button type="button" className="um-wb-text-action" disabled={!trimmedSubject || busy || hasUnreadableSource} onClick={() => build()}>
    {t('跳过问答，直接构建')}
  </button>;

  return <section className="um-wb-graph-intake" aria-label={heading}>
    {!embedded && <h2 className="text-lg font-semibold">{heading}</h2>}
    <header className="um-wb-graph-settings">
      {!embedded && <label className="um-wb-graph-field">
        {t('学习主题')}
        <input className="um-wb-studio-input" value={subject} maxLength={200} disabled={busy}
          onChange={event => setDraft(event.target.value)} />
      </label>}
      <div className="um-wb-graph-tools">
        <div className="um-wb-graph-source-row">
          <span>{t('构建资料')}{selected.length > 0 && <small>{t('已选 {0} 份资料', { 0: selected.length })}</small>}</span>
          {onOpenSources && <Tooltip>
            <TooltipTrigger asChild><button type="button" className="um-wb-text-action" onClick={onOpenSources}>
              {t(selected.length ? '管理资料' : '添加资料')}
            </button></TooltipTrigger>
            <TooltipContent>{t('你也可以稍后再添加资料。')}</TooltipContent>
          </Tooltip>}
        </div>
        <button type="button" className="um-wb-graph-options" aria-expanded={optionsOpen} aria-controls={`${id}-options`}
          onClick={() => setOptionsOpen(open => !open)}>{t('构建选项')}<CaretDown size={13} aria-hidden="true" /></button>
      </div>
      <div id={`${id}-options`} hidden={!optionsOpen}>
        <div className="um-wb-graph-option-fields">
          <div className="um-wb-graph-field">
            <label htmlFor={`${id}-track`}>{t('构建方式')}</label>
            <Select value={track} disabled={busy} onValueChange={value => setTrack(value as MotherTreeTrackPreference)}>
              <SelectTrigger id={`${id}-track`} className="um-wb-graph-select"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(trackLabels).map(([value, label]) => <SelectItem key={value} value={value}>{t(label)}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <div className="um-wb-graph-field">
            <label htmlFor={`${id}-structure`}>{t('组织方式')}</label>
            <Select value={archetype} disabled={busy} onValueChange={value => setArchetype(value as BuildArchetype)}>
              <SelectTrigger id={`${id}-structure`} className="um-wb-graph-select"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(structureLabels).map(([value, label]) => <SelectItem key={value} value={value}>{t(label)}</SelectItem>)}</SelectContent>
            </Select>
          </div>
        </div>
      </div>
      {hasUnreadableSource && <p className="um-wb-error" role="alert">{t('部分资料没有可读取正文，请取消勾选后再构建。')}</p>}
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
      initialRequirements={initialRequirements} onBuild={build} secondaryAction={embedded ? skipQuestions : undefined} />
    {!embedded && <footer className="um-wb-graph-footer">{skipQuestions}</footer>}
  </section>;
}
