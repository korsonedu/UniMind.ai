import { useState } from 'react';
import { ChatCircleText } from '@phosphor-icons/react';
import type { Message } from '@/hooks/useAgentConversation';
import { t } from '@/i18n';
import { compactStepTitle } from '@/lib/blockStudySteps';
import type { LearningActivityReference } from '@/lib/projectLearning';
import type { LearningBlock } from '@/types/knowledgeBuilder';
import type { DshCard } from './DshToolCard';

// Match the card to the user turn that created it, not just the last card in the chat.
function latestExperiment(messages: Message[], conversationId: string, blockId: number) {
  let inBlock = false;
  let latest: string | undefined;
  for (const message of messages) {
    if (message.role === 'user') {
      const activity = message.metadata?.learning_activity as LearningActivityReference | undefined;
      inBlock = message.conversation_id === conversationId && activity?.block_id === blockId;
    } else if (inBlock && Array.isArray(message.metadata?.dsh_cards)) {
      for (const { type, payload } of message.metadata.dsh_cards as DshCard[]) {
        if (type === 'learning_experiment' && payload.conversation_id === conversationId
          && typeof payload.experiment_id === 'string') latest = payload.experiment_id;
      }
    }
  }
  return latest;
}

export function useBlockExplanation(block: LearningBlock | undefined, conversationId: string, messages: Message[], allowExperiment: boolean) {
  const scope = block && `${conversationId}:${block.id}`;
  const [draft, setDraft] = useState({ scope, input: '', open: false });
  if (scope !== draft.scope) setDraft({ scope, input: '', open: false });
  const close = () => setDraft(current => current.open ? { ...current, open: false } : current);
  const entry = <button type="button" className="um-agent-button um-zen-secondary stage-ghost inline-flex items-center gap-2"
    onClick={() => setDraft({ ...draft, open: true })}>
    <ChatCircleText size={16} aria-hidden="true" />{t('讲给小宇听')}
  </button>;
  if (!block || scope !== draft.scope || !draft.open) return { entry, close };

  const question = block.core_question.trim() || t('怎么向第一次接触「{title}」的人讲清这个概念？', { title: block.short_title });
  const experiment = allowExperiment && latestExperiment(messages, conversationId, block.id);
  const studyDraft = {
    input: draft.input,
    setInput: (input: string) => setDraft(current =>
      current.scope === scope && current.input === draft.input ? { ...current, input } : current),
    placeholder: t('用自己的话讲给小宇听…'),
    message: (value: string) => [
      t('【讲给小宇听】\n知识块：{block}\n核心问题：{question}', {
        block: `${block.code} · ${block.short_title}`.replace(/\s+/g, ' '), question: question.replace(/\s+/g, ' '),
      }),
      ...(experiment ? [t('实验 ID：{id}', { id: experiment })] : []),
      t('\n【我的解释】\n{value}', { value }),
    ].join('\n'),
  };
  const panel = <section className="um-zen-stream pt-6" aria-label={t('讲给小宇听')}>
    <article className="um-zen-scene">
      <div className="um-zen-scene-heading">
        <span className="um-zen-scene-eyebrow">{t('讲给小宇听')}</span>
        <h2 className="um-zen-scene-title">{question}</h2>
        <p>{t('用自己的话讲一遍，再举个例子。小宇会根据你的讲述追问，这次练习不计分。')}</p>
      </div>
      <details className="um-zen-lesson-details">
        <summary>{t('给我一点提示')}</summary>
        <ul className="list-disc space-y-1 ps-5">
          <li>{t('一句话说清「{title}」是什么。', { title: block.short_title })}</li>
          <li>{t('串起本块的要点：{steps}', {
            steps: block.steps.map(step => compactStepTitle(t(step.step_title))).join(' · '),
          })}</li>
          <li>{t('举一个具体的例子，解释你为什么这样判断。')}</li>
          <li>{t('改变哪个条件，你的结论就可能不同？')}</li>
        </ul>
      </details>
      <div className="um-zen-action-dock">
        <button type="button" className="um-agent-button um-zen-secondary" onClick={close}>{t('返回本块学习')}</button>
      </div>
    </article>
  </section>;
  return { entry, close, panel, studyDraft };
}
