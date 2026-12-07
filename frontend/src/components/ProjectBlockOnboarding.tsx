import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { t, useLocale } from '@/i18n';
import { getBlockStudySourceScope } from '@/lib/blockStudyResources';
import { getBlockStudySteps, preferredStudyEntry } from '@/lib/blockStudySteps';
import { getBlockResources } from '@/lib/knowledgeBuilderApi';
import type { BlockLearningState } from '@/lib/knowledgeBuilderLayout';
import { useAuthStore } from '@/store/useAuthStore';
import type { KnowledgeTreeBuildDetail, LearningBlock } from '@/types/knowledgeBuilder';
import '@/styles/project-block-onboarding.css';

type Props = {
  tree: KnowledgeTreeBuildDetail;
  block: LearningBlock;
  progress?: BlockLearningState;
  canSend: boolean;
  onSend: (text: string) => void;
  onOpenStudy: (atomId: number, tab: 'overview' | 'quiz') => void;
  onOpenSources: () => void;
};

const difficultyMarks = { L1: '🟢', L2: '🟡', L3: '🔴' };

function compactStepTitle(rawTitle: string): string {
  const separator = Math.max(rawTitle.lastIndexOf('——'), rawTitle.lastIndexOf('--'));
  if (separator !== -1) {
    const suffix = rawTitle.slice(separator + 2).trim();
    if (suffix) return suffix;
  }
  const title = rawTitle.trim();
  const introduction = /^(?:(?:先|再|接着|最后)(?=[，、：:\s]|回答)|第[一二三四五六七八九十\d]+步)[，、：:\s]*(?:回答[：:\s]*)?/;
  return title.replace(introduction, '') || title;
}

export function ProjectBlockOnboarding({ tree, block, progress, canSend, onSend, onOpenStudy, onOpenSources }: Props) {
  useLocale();
  const userId = useAuthStore(state => state.user?.id);
  const groups = useMemo(() => getBlockStudySteps(block, tree.atoms), [block, tree.atoms]);
  const [selection, setSelection] = useState<{ stepId: number; atomId?: number }>();
  const [summaryExpanded, setSummaryExpanded] = useState(false);
  const activeGroup = groups.find(({ step }) => step.id === selection?.stepId)
    ?? groups[progress?.completedSteps ?? 0] ?? groups[0];
  const activeEntry = activeGroup?.entries.find(({ atom }) => atom.id === selection?.atomId)
    ?? preferredStudyEntry(activeGroup?.entries ?? []);
  const resources = useQuery({
    queryKey: ['knowledge-block-resources', userId, tree.id, block.id],
    queryFn: () => getBlockResources(tree.id, block.id, undefined, { includeCandidates: false }),
  });
  const coreQuestion = block.core_question?.trim() || block.short_title;
  const summary = block.narrative_summary?.trim();

  const heading = <header className="um-block-onboarding-mainline">
    <div className="um-block-onboarding-toprow">
      <p className="um-block-onboarding-badge">{t('本块导学 · 共 {count} 个递进步骤', { count: groups.length })}</p>
      {summary && <button type="button" className="um-block-onboarding-summary-toggle" aria-expanded={summaryExpanded}
        onClick={() => setSummaryExpanded(expanded => !expanded)}>
        {t(summaryExpanded ? '收起四步脉络导读 ▴' : '展开四步脉络导读 ▾')}
      </button>}
    </div>
    <h2>{t(coreQuestion)}</h2>
    {summary && summaryExpanded && <p className="um-block-onboarding-summary">{t(summary)}</p>}
    {groups.length > 0 && <div role="group" aria-label={t('本块递进步骤')} className="um-block-onboarding-pipeline">
      {groups.map(({ step }) => {
        const selected = step.id === activeGroup?.step.id;
        return <button key={step.id} type="button" className="um-agent-button um-block-onboarding-step-card" aria-pressed={selected}
          onClick={() => setSelection({ stepId: step.id })} title={step.step_title}>
          <strong>STEP {step.step_index}{selected && <span aria-hidden="true"> ●</span>}</strong> <span>{compactStepTitle(t(step.step_title))}</span>
        </button>;
      })}
    </div>}
  </header>;

  if (!activeGroup || !activeEntry) return <section className="um-block-onboarding">
    <div className="um-block-onboarding-body">{heading}</div>
  </section>;

  const { atom, difficulty, core } = activeEntry;
  const { step, entries } = activeGroup;
  const alignedCount = getBlockStudySourceScope(resources.data?.source_alignments ?? [], atom.id, true).alignments.length;
  const stepIndex = step.step_index;
  const name = t(atom.name);
  const elements = atom.key_elements ?? [];
  const takeawayCards = elements.length ? elements : [...new Set(entries.map(entry => entry.atom.goal_statement).filter(Boolean))];
  const quickQuestions = [
    t('💡 用通俗例子讲清「{name}」', { name }),
    t('📊 梳理本节的核心对比与关键要素'),
    t('📝 出一道 Step {stepIndex} 概念辨析题考考我', { stepIndex }),
  ];

  const sendQuestion = (question: string) => onSend(t(`【学习上下文】
知识块：{block}
步骤：STEP {stepIndex} · {stepTitle}
知识点：{atom}
掌握目标（goal_statement）：{goal}
核心要素（key_elements）：{elements}

【我的问题】
{question}`, {
    block: `${block.code} · ${block.short_title}`,
    stepIndex,
    stepTitle: step.step_title,
    atom: atom.name,
    goal: atom.goal_statement ?? '',
    elements: JSON.stringify(elements),
    question,
  }));
  const openOverview = () => onOpenStudy(atom.id, 'overview');

  return <section className="um-block-onboarding">
    <div className="um-block-onboarding-body">
      {heading}
      <article className="um-block-onboarding-focus">
        <header className="um-block-onboarding-focus-heading">
          <div className="um-block-onboarding-focus-title">
            <h3>{t('当前第 {stepIndex} 步 · {name}', { stepIndex, name })}</h3>
            <span className="um-block-onboarding-difficulty" data-tier={difficulty.tier}>
              <span aria-hidden="true">{difficultyMarks[difficulty.tier]}</span> {difficulty.tier} {t(core ? '核心' : '拓展')}
            </span>
          </div>
          {alignedCount > 0
            ? <button type="button" className="um-agent-button um-block-onboarding-pill um-block-onboarding-source" onClick={openOverview}>
              {t('📌 已对齐 {count} 处资料切片', { count: alignedCount })}
            </button>
            : resources.isPending ? <span role="status" className="um-block-onboarding-source-status">{t('正在读取资料切片…')}</span>
              : resources.isError ? <span role="alert" className="um-block-onboarding-source-status">
                {t('资料切片暂时无法读取。')} <button type="button" className="um-block-onboarding-retry"
                  onClick={() => void resources.refetch()}>{t('重试')}</button>
              </span> : <button type="button" className="um-agent-button um-block-onboarding-pill um-block-onboarding-source"
                onClick={onOpenSources}>
                {t('🌐 AI微课件已就绪 · + 绑定资料')}
              </button>}
        </header>
        {entries.length > 1 && <div className="um-block-onboarding-atoms" role="group" aria-label={t('本步知识点')}>
          {entries.map(entry => <button type="button" className="um-agent-button um-block-onboarding-pill" key={entry.atom.id}
            aria-pressed={atom.id === entry.atom.id} onClick={() => setSelection({ stepId: step.id, atomId: entry.atom.id })}>
            {t(entry.atom.name)}
          </button>)}
        </div>}
        {takeawayCards.length > 0 && <section className="um-block-onboarding-takeaways">
          <div className="um-block-onboarding-takeaways-intro">
            <h4>{t('核心讲义速览')}</h4>
            {elements.length > 0 && atom.goal_statement && <p>{t(atom.goal_statement)}</p>}
          </div>
          <ol>
            {takeawayCards.map((item, index) => <li key={index}>
              <span aria-hidden="true">{index + 1}</span>{t(item)}
            </li>)}
          </ol>
        </section>}
        <div className="um-block-onboarding-actions">
          <button type="button" className="um-agent-button um-agent-button-primary" onClick={openOverview}>
            {alignedCount > 0 ? t('📖 查看微课件与原文切片 ({count})', { count: alignedCount }) : t('✨ 查看本节 AI 微课件')}
          </button>
          <button type="button" className="um-agent-button um-block-onboarding-coach" disabled={!canSend} onClick={() => sendQuestion(
            t('请围绕该步骤先用通俗、结构化的对比或例子把核心要点讲清楚，紧接着在结尾抛出一道轻量级的判断或辨析小问题让我作答。'),
          )}>
            {t('💬 让小宇从 Step {stepIndex} 开始带学', { stepIndex })}
          </button>
          <button type="button" className="um-agent-button" onClick={() => onOpenStudy(atom.id, 'quiz')}>
            {t('⚡ 直接做题自测')}
          </button>
        </div>
      </article>
    </div>
    <div className="um-block-onboarding-prompts" role="group" aria-label={t('快捷提问')}>
      {quickQuestions.map(question => <button type="button" className="um-agent-button um-block-onboarding-pill"
        key={question} disabled={!canSend} onClick={() => sendQuestion(question.replace(/^\S+\s/, ''))}>
        {question}
      </button>)}
    </div>
  </section>;
}
