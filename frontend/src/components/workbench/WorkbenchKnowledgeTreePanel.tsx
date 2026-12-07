import { useId } from 'react';
import { TreeStructure } from '@phosphor-icons/react';
import { t } from '@/i18n';
import { isBuildingMotherTree, type useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import { selectedReadySources } from '@/lib/workbenchApi';
import type { ProjectMotherTreeSummary } from '@/types/motherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

const trackLabels = {
  auto: '自动',
  fast: '快速通道',
  full: '完整母树',
  ungrounded: '通用主题',
  canonical: '标准母树',
} as const;
const stageLabels: Record<string, string> = {
  archetype_dispatch: '正在准备构建',
  outline_and_atoms: '资料目录归并、细点抽取与溯源',
  atom_edges: '前置关系裁决',
  kernel_clustering: '多信号核聚块与修补',
  interblock_graph: '块间关系编排',
  intrablock_steps_and_interfaces: '学习步骤与块间接口编排',
  publication: '正在发布',
  completed: '发布完成',
};

export function WorkbenchKnowledgeTreePanel({ selected, motherTrees, onOpenGraph, onOpenIntake }: {
  selected: ProjectSourceSummary[];
  motherTrees: ReturnType<typeof useWorkbenchMotherTrees>;
  onOpenGraph: (buildId: string) => void;
  onOpenIntake: (build?: ProjectMotherTreeSummary) => void;
}) {
  const id = useId();
  const { list, hasActiveBuilds, pollError, resume, graft } = motherTrees;
  const sourceIds = selectedReadySources(selected).map(source => source.id);
  const hasGraph = list.data?.some(tree => tree.status === 'COMPLETED');

  return <section className="um-wb-mother-tree" aria-labelledby={`${id}-heading`}>
    <h3 id={`${id}-heading`}><TreeStructure size={18} weight="duotone" aria-hidden="true" />{t('知识母树')}</h3>
    <button className="um-agent-button um-agent-button-primary" type="button" onClick={() => onOpenIntake()}>
      {t(hasGraph ? '新建知识图谱' : '构建知识图谱')}
    </button>
    {list.isPending && <p className="um-wb-muted" role="status">{t('正在读取知识母树…')}</p>}
    {list.isError && <button className="um-agent-button" type="button" onClick={() => void list.refetch()}>
      {t('知识母树读取失败，重试')}
    </button>}
    {pollError && hasActiveBuilds && <p className="um-wb-muted" role="status">{t('暂时无法更新构建进度，正在等待下次查询。')}</p>}
    {!!list.data?.length && <ul className="um-wb-mother-tree-list">
      {list.data.map(tree => {
        const grafting = graft.isPending && graft.variables.buildId === tree.id;
        const resuming = resume.isPending && resume.variables === tree.id;
        const newSourceIds = tree.status === 'COMPLETED'
          ? sourceIds.filter(sourceId => !tree.source_ids.includes(sourceId))
          : [];
        return <li className="um-wb-mother-tree-card" key={tree.id}>
          <strong>{tree.subject}</strong>
          <div className="um-wb-mother-tree-badges">
            {tree.grounding_mode === 'source_grounded' && <span>{t('资料驱动')}</span>}
            <span>{t(trackLabels[tree.build_track])}</span>
          </div>
          {isBuildingMotherTree(tree) && <div className="um-wb-mother-tree-progress">
            <p className="um-wb-studio-status" role="status">
              <span key={tree.status === 'PENDING' ? tree.status : tree.current_stage}>
                {t(tree.status === 'PENDING' ? '等待构建' : stageLabels[tree.current_stage] ?? '正在构建…')}
              </span>
            </p>
            <div className="um-wb-mother-tree-progress-track" aria-hidden="true" />
          </div>}
          {tree.status === 'FAILED' && <div className="um-wb-note-editor">
            <p className="um-wb-error" role="alert">{tree.error_message || t('知识母树构建失败')}</p>
            {tree.can_resume && <button className="um-agent-button" type="button"
              disabled={resume.isPending} onClick={() => resume.mutate(tree.id)}>
              {t(resuming ? '正在续建…' : '断点续建')}
            </button>}
            <button className="um-agent-button" type="button" onClick={() => onOpenIntake(tree)}>
              {t('补充需求并重建')}
            </button>
          </div>}
          {tree.status === 'COMPLETED' && <>
            <p className="um-wb-muted">{[
              tree.stats.block_count !== undefined && t('{0} 个块', { 0: tree.stats.block_count }),
              tree.stats.atom_count !== undefined && t('{0} 个细点', { 0: tree.stats.atom_count }),
              t('已纳入 {0} 份资料', { 0: tree.source_ids.length }),
            ].filter(Boolean).join(' · ')}</p>
            <div className="um-wb-studio-tools">
              <button className="um-agent-button" type="button" onClick={() => onOpenGraph(tree.id)}>{t('打开图谱')}</button>
              {!!newSourceIds.length && <button className="um-agent-button um-wb-mother-tree-graft" type="button"
                disabled={graft.isPending} onClick={() => graft.mutate({ buildId: tree.id, newSourceIds })}>
                {grafting ? t('正在增量更新…') : t('检测到 {0} 份新资料 · 增量嫁接更新', { 0: newSourceIds.length })}
              </button>}
            </div>
          </>}
        </li>;
      })}
    </ul>}
  </section>;
}
