import type {
  ProjectQuestionItemDetail, ProjectQuestionOption, ProjectQuestionType, QuestionAnswerValue,
} from '@/types/workbench';
import { t } from '@/i18n';

export const questionTypes = {
  single_choice: '单选题',
  multiple_choice: '多选题',
  true_false: '判断题',
  fill_blank: '填空题',
  subjective: '主观题',
} satisfies Record<ProjectQuestionType, string>;

export type QuestionFilter = 'all' | 'unanswered' | 'wrong' | 'favorite';
export type QuestionMode = 'practice' | 'memorize' | 'exam';
export type QuestionDrafts = Record<string, QuestionAnswerValue>;

export function filterQuestions(items: ProjectQuestionItemDetail[], filter: QuestionFilter, type: ProjectQuestionType | '') {
  return items.filter(({ question_type, progress }) =>
    (!type || type === question_type) && (
      filter === 'all' ||
      (filter === 'unanswered' && progress.attempt_count === 0) ||
      (filter === 'wrong' && progress.is_correct === false) ||
      (filter === 'favorite' && progress.is_favorite)
    ));
}

export function accuracyPercent(correct: number, answered: number) {
  return answered > 0 ? Math.round(correct / answered * 100) : 0;
}

export function questionProgressStats(items: ProjectQuestionItemDetail[]) {
  const stats = { total: items.length, answered: 0, correct: 0, wrong: 0, favorites: 0 };
  for (const { progress } of items) {
    if (progress.attempt_count > 0) stats.answered++;
    if (progress.is_correct === true) stats.correct++;
    if (progress.is_correct === false) stats.wrong++;
    if (progress.is_favorite) stats.favorites++;
  }
  return { ...stats, accuracy: accuracyPercent(stats.correct, stats.answered) };
}

export function answerTokens(answer: QuestionAnswerValue) {
  return Array.isArray(answer) ? answer : answer === null ? [] : [answer];
}

export function normalizeDraft(answer: QuestionAnswerValue) {
  if (Array.isArray(answer)) {
    const values = answer.map(part => part.trim());
    return values.some(Boolean) ? values : null;
  }
  return answer?.trim() || null;
}

export function examAnswers(items: ProjectQuestionItemDetail[], drafts: QuestionDrafts) {
  return items.flatMap(({ id }) => {
    const answer = normalizeDraft(drafts[id] ?? null);
    return answer === null ? [] : [{ item_id: id, answer }];
  });
}

export function formatQuestionAnswer(answer: QuestionAnswerValue, type: ProjectQuestionType) {
  if (type === 'true_false') {
    if (answer === 'T') return t('正确 (T)');
    if (answer === 'F') return t('错误 (F)');
  }
  if (Array.isArray(answer)) {
    return answer.map(part => part || '—').join(type === 'fill_blank' ? ' / ' : '、');
  }
  return answer ?? '';
}

export function questionOptions(item: ProjectQuestionItemDetail): ProjectQuestionOption[] {
  if (item.question_type === 'true_false') return [{ key: 'T', text: t('正确 (T)') }, { key: 'F', text: t('错误 (F)') }];
  return item.options;
}

export function questionNumber(item: ProjectQuestionItemDetail) {
  return item.number_label || String(item.order_index + 1);
}

export function buildXiaoYuQuestionPrompt(item: ProjectQuestionItemDetail, answer: QuestionAnswerValue, official = item.correct_answer) {
  const options = item.options.map(option => `${option.key}. ${option.text}`).join('\n');
  const userAnswer = formatQuestionAnswer(answer, item.question_type) || '未作答';
  const officialAnswer = formatQuestionAnswer(official, item.question_type);
  return [
    '请用中文逐步讲解这道题，说明解题思路和关键步骤。如果我的答案有误，请指出原因。',
    item.material_stem && `【材料】\n${item.material_stem}`,
    `【题干】\n${item.prompt}`,
    options && `【选项】\n${options}`,
    `【我的答案】\n${userAnswer}`,
    officialAnswer && `【原卷答案】\n${officialAnswer}`,
  ].filter(Boolean).join('\n\n');
}

export function formatExamDuration(seconds: number) {
  const minutes = Math.floor(seconds / 60);
  return `${String(minutes).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
}
