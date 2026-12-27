import { useState } from 'react';
import { useAgentReply } from '@/pages/xiaoyu/visuals/agentReplyContext';
import { PracticeQuizCard } from '@/pages/xiaoyu/visuals/PracticeQuizCard';
import { MarkdownContent } from './MarkdownContent';
import { visibleExposure } from '@/lib/learningExposure';
import { t, useLocale } from '@/i18n';
import { DshActionCard, type ActionPayload } from './DshActionCard';
import { Link } from 'react-router-dom';
import { InlineVisualCard } from '@/components/InlineVisualCard';
import { SharedAccordion } from '@/components/ui/accordion';
import type { VisualData } from '@/pages/xiaoyu/visuals';
import { PracticeResultCard, type PracticeResultPayload } from '@/pages/xiaoyu/visuals/PracticeResultCard';

export type DshCard = VisualData & { tool: string };
type Question = { id?: number; text: string; kp_name?: string; options?: string[] | Record<string, string>; answer?: string };

export function taskCardLink(card: DshCard) {
  if (card.type !== 'data_card') return;
  const link = (card.payload.cta as { link?: string } | undefined)?.link;
  return typeof link === 'string' && link.startsWith('/xiaoyu?project=') && link.includes('&learning_task=') ? link : undefined;
}

function ChatLearningTask({ card }: { card: DshCard }) {
  const { mobileLearning, conversationId } = useAgentReply();
  const project = mobileLearning?.project;
  const [displayed, setDisplayed] = useState(false);
  if (!project || !mobileLearning) return <InlineVisualCard visual={card} />;
  const link = taskCardLink(card);
  const task = mobileLearning.tasks.find(item => link === `/xiaoyu?project=${project.project_id}&learning_task=${item.id}`);
  if (!task && mobileLearning.taskQuery.isFetching) return <p role="status">{t('正在读取任务…')}</p>;
  if (!task || task.is_current === false || task.status === 'unavailable' ||
      (project.status !== 'active' && !(project.status === 'preparing' && task.purpose === 'diagnostic'))) return <InlineVisualCard visual={card} />;
  if (!displayed && task.status === 'completed') return <button type="button" className="um-agent-button"
    onClick={() => setDisplayed(true)}>{t('查看作答与结果')} · {task.title}</button>;
  if (!displayed) setDisplayed(true);
  return <section className="um-visual-card" data-visual-type="practice_quiz">
    <div className="um-visual-body">
      {!!card.payload.note && <p className="um-visual-note">{t(String(card.payload.note))}</p>}
      {task.instructions && task.instructions !== task.payload.questions[0]?.text && <MarkdownContent content={task.instructions} />}
      <PracticeQuizCard key={task.id} payload={{ ...task.payload, learning_task_id: task.id, assistance: task.assistance,
        project_id: project.project_id, conversation_id: conversationId, response_type: task.response_type,
        label_source: task.summary?.label_source }} onResult={mobileLearning.refresh} />
    </div>
  </section>;
}

export function DshToolCard({ card, messageId }: { card: DshCard; messageId?: number }) {
  useLocale();
  if (taskCardLink(card) || (messageId && (card.type === 'practice_quiz' || (card.type === 'data_card' && card.tool === 'manage_learning_tasks')))) {
    const quiz = card.type === 'practice_quiz';
    return <div ref={visibleExposure(messageId, quiz ? 'practice_card' : 'chat_card', quiz ? card.type : card.tool)}>
      {quiz ? <InlineVisualCard visual={card} /> : <ChatLearningTask card={card} />}
    </div>;
  }
  if (card.type === 'faq_draft') return null;
  if (card.type === 'diagnostic_quiz') return <DshActionCard payload={card.payload as unknown as ActionPayload} />;
  if (card.type === 'question_preview') {
    const questions = card.payload.questions as Question[];
    return <div className="um-visual-card"><div className="um-visual-body"><div className="um-visual-question-preview space-y-4">
      <h3 className="text-sm font-semibold">{String(card.payload.title)}</h3>
      {questions.map((question, index) => <div key={question.id ?? index} className="space-y-2 border-t border-border/60 pt-3 text-sm leading-6">
        <p className="text-xs text-muted-foreground">{question.kp_name} {question.id ? `· #${question.id}` : ''}</p>
        <p className="whitespace-pre-wrap">{question.text}</p>
        {question.options && Object.entries(question.options).map(([key, value]) => <p key={key} className="text-foreground/60">{Array.isArray(question.options) ? String.fromCharCode(65 + Number(key)) : key}．{String(value)}</p>)}
        {question.answer && (
          <SharedAccordion
            className="pt-1"
            triggerClassName="px-3 py-2 text-xs font-medium text-muted-foreground hover:text-foreground"
            contentClassName="px-3 pb-2.5 text-sm text-foreground"
            items={[{
              id: `answer-${question.id ?? index}`,
              trigger: t('参考答案'),
              content: <p className="whitespace-pre-wrap pt-1">{question.answer}</p>,
            }]}
          />
        )}
      </div>)}
      {!questions.length && <p className="text-sm text-muted-foreground">{t('暂无匹配题目。')}</p>}
      <p className="text-xs text-muted-foreground/80">{t('只读题目预览；作答与批改请进入习题训练。')}</p>
      <Link to="/tests" className="inline-block text-xs underline underline-offset-4">{t('进入习题训练 →')}</Link>
    </div></div></div>;
  }
  if (card.type === 'practice_quiz' || card.type === 'learning_experiment') return <InlineVisualCard visual={card} />;
  if (card.type === 'practice_result') return <section className="um-visual-card"><div className="um-visual-body"><PracticeResultCard payload={card.payload as unknown as PracticeResultPayload} snapshot /></div></section>;
  if (!['data_card', 'knowledge_map', 'latex_derivation', 'step_solution', 'function_graph', 'action_cards', 'concept_diagram', 'comparison_table', 'storyboard'].includes(card.type)) return null;
  return <InlineVisualCard visual={card} />;
}
