import { useId, useState } from 'react';
import { TreeStructure } from '@phosphor-icons/react';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { t, useLocale } from '@/i18n';
import type { ProjectLearning } from '@/lib/projectLearning';
import { isBuildingMotherTree, type useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

interface ProjectKnowledgeIntakeProps {
  project: ProjectLearning;
  motherTrees: ReturnType<typeof useWorkbenchMotherTrees>;
  selected: readonly ProjectSourceSummary[];
  onOpenSources: () => void;
  compact?: boolean;
  onStartBuild?: () => void;
}

export function ProjectKnowledgeIntake({ project, motherTrees, selected, onOpenSources, compact, onStartBuild }: ProjectKnowledgeIntakeProps) {
  useLocale();
  const id = useId();
  const [draft, setDraft] = useState<string>();
  const [open, setOpen] = useState(false);
  const subject = draft ?? project.name.trim().slice(0, 200);
  const { list, hasActiveBuilds, pollError, create, resume } = motherTrees;
  const active = list.data?.find(isBuildingMotherTree);
  const failed = active ? undefined : list.data?.find(tree => tree.status === 'FAILED');
  const heading = t('让我们一起来构建一个知识图谱');
  const description = t('输入学习主题，或添加课件、视频和笔记作为构建资料。');
  const status = active && t(active.status === 'PENDING' ? '等待构建' : '正在构建知识图谱…');

  const buildControls = <>
    <form className="grid w-full max-w-sm gap-2 text-start" onSubmit={event => {
      event.preventDefault();
      if (!subject.trim() || hasActiveBuilds || create.isPending || resume.isPending) return;
      create.mutate({ project_id: project.project_id, subject: subject.trim(), source_ids: selected.map(source => source.id) }, { onSuccess: onStartBuild });
    }}>
      <label className="text-sm" htmlFor={`${id}-subject`}>{t('学习主题')}</label>
      <input id={`${id}-subject`} className="um-wb-studio-input" value={subject} maxLength={200}
        onChange={event => setDraft(event.target.value)} />
      {!!selected.length && <p className="um-wb-muted">{t('已选 {0} 份资料用于构建', { 0: selected.length })}</p>}
      <div className="um-wb-studio-tools">
        <button type="submit" className="um-agent-button um-agent-button-primary"
          disabled={!subject.trim() || hasActiveBuilds || create.isPending || resume.isPending}>
          {t(create.isPending ? '正在创建…' : '构建知识图谱')}
        </button>
        <button type="button" className="um-agent-button" onClick={() => {
          setOpen(false);
          onOpenSources();
        }}>{t('添加资料')}</button>
      </div>
    </form>
    {status && <p role="status" className="um-wb-muted">{status}</p>}
    {pollError && hasActiveBuilds && <p role="status" className="um-wb-muted">
      {t('暂时无法更新构建进度，正在等待下次查询。')}
    </p>}
    {failed && <div className="grid gap-2">
      <p role="alert" className="um-wb-error">{failed.error_message || t('知识母树构建失败')}</p>
      {failed.can_resume && <button type="button" className="um-agent-button justify-self-center"
        disabled={create.isPending || resume.isPending} onClick={() => resume.mutate(failed.id, { onSuccess: onStartBuild })}>
        {t(resume.isPending ? '正在续建…' : '断点续建')}
      </button>}
    </div>}
  </>;

  if (compact) return <Dialog open={open} onOpenChange={setOpen}>
    <div className="um-wb-pane-header um-wb-studio-tools shrink-0">
      <DialogTrigger asChild><button type="button" className="um-agent-button">
        <TreeStructure size={16} weight="duotone" aria-hidden="true" />{heading}
      </button></DialogTrigger>
      {!open && status && <span role="status" className="um-wb-muted">{status}</span>}
    </div>
    <DialogContent>
      <DialogHeader><DialogTitle>{heading}</DialogTitle><DialogDescription>{description}</DialogDescription></DialogHeader>
      {buildControls}
    </DialogContent>
  </Dialog>;

  return <section className="um-wb-overview um-wb-overview-empty" aria-labelledby={`${id}-heading`}>
    <div className="um-wb-overview-icon"><TreeStructure size={25} weight="duotone" aria-hidden="true" /></div>
    <h2 id={`${id}-heading`}>{heading}</h2>
    <p>{description}</p>
    {buildControls}
  </section>;
}
