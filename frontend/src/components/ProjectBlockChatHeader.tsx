import { useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowsOutSimple } from '@phosphor-icons/react';
import { t, useLocale } from '@/i18n';
import type { AdaptedBlock, BlockLearningState } from '@/lib/knowledgeBuilderLayout';
import type { LearningActivityReference, ProjectLearning } from '@/lib/projectLearning';
import { queryKeys } from '@/lib/queryKeys';
import { useAuthStore } from '@/store/useAuthStore';
import type { KnowledgeTreeBuildDetail } from '@/types/knowledgeBuilder';
import { BlockStudyDialog } from './BlockStudyDialog';
import { FullscreenBlock } from './KnowledgeBuilderGraph';
import '@/styles/knowledge-builder.css';
import '@/styles/project-knowledge-graph.css';

export function ProjectBlockChatHeader({ tree, block, project, progress, learningActivity, connectBlockChat, onBack }: {
  tree: KnowledgeTreeBuildDetail;
  block: AdaptedBlock;
  project: ProjectLearning;
  progress?: BlockLearningState;
  learningActivity: LearningActivityReference;
  connectBlockChat: () => Promise<boolean>;
  onBack: () => void;
}) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const queryClient = useQueryClient();
  const [fullscreen, setFullscreen] = useState(false);
  const [study, setStudy] = useState<{ atomId?: number | null }>();
  const fullscreenButton = useRef<HTMLButtonElement>(null);
  const title = `${block.code} · ${block.shortTitle}`;
  const completedSteps = progress?.completedSteps ?? 0;
  const studyBlock = study && tree.blocks.find(item => item.id === block.id);
  function closeFullscreen() {
    setFullscreen(false);
    requestAnimationFrame(() => fullscreenButton.current?.focus());
  }

  return <header className="um-block-chat-header">
    <div className="um-block-chat-heading">
      <button type="button" className="um-agent-button" onClick={onBack}
        aria-label={t('返回知识图谱')} title={t('返回知识图谱')}>
        <ArrowLeft size={16} aria-hidden="true" /><span>{t('返回知识图谱')}</span>
      </button>
      <h1 title={title}>{title}</h1>
      <button type="button" className="um-agent-button um-block-chat-fullscreen"
        ref={fullscreenButton} aria-label={t('全屏查看本块步骤图')} title={t('全屏查看本块步骤图')}
        onClick={() => setFullscreen(true)}>
        <ArrowsOutSimple size={16} aria-hidden="true" /><span>{t('全屏查看本块步骤图')}</span>
      </button>
    </div>
    {fullscreen && <FullscreenBlock block={block} tree={tree} onClose={closeFullscreen}
      stepProgress={{ completedSteps }}
      onStudyBlock={(_, atomId) => { setFullscreen(false); setStudy({ atomId }); }} />}
    {studyBlock && <BlockStudyDialog tree={tree} block={studyBlock} project={project} inProjectWorkspace
      learningActivity={learningActivity} connectBlockChat={connectBlockChat}
      initialAtomId={study?.atomId} onClose={() => {
        setStudy(undefined);
        requestAnimationFrame(() => fullscreenButton.current?.focus());
      }} onChanged={() => {
        void queryClient.invalidateQueries({ queryKey: queryKeys.knowledgeBuilder.detail(tree.id) });
        void queryClient.invalidateQueries({ queryKey: ['knowledge-tree-public-assets', userId, tree.id] });
      }} />}
  </header>;
}
