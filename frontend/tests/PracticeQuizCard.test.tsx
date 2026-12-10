import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { AxiosError, AxiosHeaders } from 'axios';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLocale } from '@/i18n';
import { PracticeQuizCard, type PracticePayload } from '@/pages/xiaoyu/visuals/PracticeQuizCard';
import { useExamActivityStore } from '@/store/useExamActivityStore';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));

vi.mock('@/lib/api', () => ({ default: api, backgroundRequest: { background: true } }));
vi.mock('@/hooks/useLearningSession', () => ({ useLearningSession: vi.fn() }));
vi.mock('@/store/useAuthStore', () => ({
  useAuthStore: (select: (state: { user: { id: number } }) => unknown) => select({ user: { id: 7 } }),
}));

const bankQuestionId = 123;
const examId = 456;
const projectId = 21;
const diagnoseUrl = '/quizzes/misconceptions/diagnose/';
const resolveUrl = '/quizzes/misconceptions/resolve/';
const submitUrl = '/quizzes/submit-exam/';
const correctAnswer = '低票息债券更敏感';
const wrongAnswer = '高票息债券更敏感';
const questionText = '同期限、同收益率的两张债券，哪张对利率变化更敏感？';
const analysis = '票息越高，现金流越早收回，加权回款时间越短。';

const practice: PracticePayload = {
  practice_id: '7c573688-ff8d-4e5a-91c2-0ee780dffed4',
  title: '久期练习',
  questions: [{ id: bankQuestionId, text: questionText, q_type: 'objective', options: [correctAnswer, wrongAnswer] }],
  project_id: projectId,
  conversation_id: 'duration-conversation',
};

const diagnosis = {
  bug_id: 'duration-payment-timing',
  bug_name: '把高票息当成高利率风险',
  mind_read: '我看到票息更高，就觉得利率一变，价格受到的冲击会更大。',
  old_mental_model: '票息越高 → 利率风险越大',
  correct_boundary: '现金流收得越早 → 久期越短',
  anti_pitfall_rule: '先看钱什么时候收回来，再判断利率风险。',
  challenge_id: 62,
  cleared: false,
  note_saved: false,
  rematch: {
    question: '同样五年期、同收益率的两笔借款，按年回款与到期一次还清，哪笔利率风险更高？',
    options: [
      { key: 'A', text: '按年回款的借款', is_correct: false, feedback: '想想已经收回的现金还会不会受利率影响。' },
      { key: 'B', text: '到期一次还清的借款', is_correct: true, feedback: '对，回款越晚，久期越长。' },
    ],
  },
};

const bug = { bug_id: diagnosis.bug_id, bug_name: diagnosis.bug_name };

function apiError(status: number, data = {}) {
  const config = { headers: new AxiosHeaders() };
  return new AxiosError('Request failed', undefined, config, undefined, {
    data, status, statusText: '', headers: {}, config,
  });
}

function mockGrade(correct: boolean, questionId: number | null = bankQuestionId) {
  api.get.mockImplementation(async (url: string) => {
    if (url === `/quizzes/submissions/${practice.practice_id}/`) {
      throw apiError(404);
    }
    if (url !== `/quizzes/exams/${examId}/`) throw new Error(`Unexpected GET ${url}`);
    return { data: {
      status: 'completed',
      total_score: Number(correct),
      max_score: 1,
      graded_count: 1,
      total_questions: 1,
      correct_count: Number(correct),
      results: [{
        question_id: questionId,
        question_text: questionText,
        user_answer: correct ? correctAnswer : wrongAnswer,
        position: 1,
        status: 'graded',
        score: Number(correct),
        max_score: 1,
        is_correct: correct,
        correct_answer: correctAnswer,
        feedback: '',
        analysis,
        ...(!correct ? { misconception_label: diagnosis.bug_name } : {}),
      }],
    } };
  });
}

async function submitPractice(answer: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const onResult = vi.fn();
  render(<QueryClientProvider client={client}><MemoryRouter>
    <PracticeQuizCard payload={practice} onResult={onResult} />
  </MemoryRouter></QueryClientProvider>);

  const options = screen.getByRole('group', { name: '选择答案' });
  const answerButton = within(options).getByRole('button', { name: new RegExp(answer) });
  await waitFor(() => expect((answerButton as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(answerButton);
  fireEvent.click(screen.getByRole('button', { name: '提交批改' }));

  const replayLink = await screen.findByRole('link', { name: '打开逐题复盘' });
  expect(replayLink.getAttribute('href')).toBe(`/tests/results/${examId}?project=${projectId}&conversation=${practice.conversation_id}`);
  expect(onResult).toHaveBeenCalled();
  expect(api.post).toHaveBeenCalledWith(submitUrl, {
    submission_id: practice.practice_id,
    answers: [{ question_id: bankQuestionId, answer }],
  });
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  setLocale('zh-CN');
});

afterEach(() => {
  cleanup();
  useExamActivityStore.getState().clear();
});

describe('随堂练习的错因诊断与换壳再战', () => {
  it('答错后展示两种思维公式，允许改选变式题，并在保存成功后清除雷达里的 Bug', async () => {
    mockGrade(false);
    let confirmResolution!: () => void;
    const resolutionPending = new Promise<void>(resolve => { confirmResolution = resolve; });
    api.post.mockImplementation(async (url: string) => {
      if (url === submitUrl) return { data: { exam_id: examId } };
      if (url === diagnoseUrl) return { data: diagnosis };
      if (url === resolveUrl) {
        await resolutionPending;
        return { data: {
          active_bugs: [{ bug_id: 'other-practice-bug', bug_name: '另一组练习的误区' }],
          cleared_bugs: [bug],
          note_saved: true,
          anti_pitfall_rule: diagnosis.anti_pitfall_rule,
        } };
      }
      throw new Error(`Unexpected POST ${url}`);
    });

    await submitPractice(wrongAnswer);

    expect(await screen.findByText(diagnosis.mind_read, { exact: false })).toBeTruthy();
    expect(api.post.mock.calls.find(([url]) => url === diagnoseUrl)?.[1]).toMatchObject({
      question_id: bankQuestionId,
      question_text: questionText,
      user_answer: wrongAnswer,
      correct_answer: correctAnswer,
      exam_id: examId,
      position: 1,
      project_id: projectId,
    });
    expect(screen.getByText(diagnosis.old_mental_model).closest('[data-model="old"]')?.textContent).toContain('你刚才脑子里的隐形公式');
    expect(screen.getByText(diagnosis.correct_boundary).closest('[data-model="correct"]')?.textContent).toContain('真正的底层分界线');

    const details = screen.getByText(analysis).closest('details');
    expect(details?.open).toBe(false);
    fireEvent.click(screen.getByText(/查看传统详细解析/));
    expect(details?.open).toBe(true);

    const radar = screen.getByText(/思维 Bug 雷达/).closest('.um-misconception-radar') as HTMLElement;
    const capturedChip = within(radar).getByText(/捕获 Bug/).closest('[data-cleared]');
    expect(capturedChip?.getAttribute('data-cleared')).toBe('false');
    expect(capturedChip?.textContent).toContain(diagnosis.bug_name);

    expect(screen.queryByText(diagnosis.rematch.question)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /懂了，10 秒换壳再考我一次/ }));
    const practiceCard = screen.getByRole('region', { name: practice.title });
    expect(within(practiceCard).getByText(diagnosis.rematch.question)).toBeTruthy();
    const [incorrectOption, correctOption] = diagnosis.rematch.options;
    fireEvent.click(screen.getByRole('button', { name: new RegExp(incorrectOption.text) }));
    expect(screen.getByText(incorrectOption.feedback, { exact: false })).toBeTruthy();
    expect(api.post.mock.calls.some(([url]) => url === resolveUrl)).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: new RegExp(correctOption.text) }));
    await waitFor(() => expect(api.post.mock.calls.find(([url]) => url === resolveUrl)?.[1]).toMatchObject({
      bug_id: diagnosis.bug_id,
      bug_name: diagnosis.bug_name,
      question_id: bankQuestionId,
      exam_id: examId,
      challenge_id: diagnosis.challenge_id,
      option_key: correctOption.key,
      anti_pitfall_rule: diagnosis.anti_pitfall_rule,
      save_note: true,
    }));
    expect(capturedChip?.getAttribute('data-cleared')).toBe('false');
    expect(screen.queryByText(/扳回一城！思维 Bug/)).toBeNull();

    confirmResolution();
    expect(await screen.findByText(`扳回一城！思维 Bug「${diagnosis.bug_name}」已清除`, { exact: false })).toBeTruthy();
    expect(screen.getByText(diagnosis.anti_pitfall_rule)).toBeTruthy();
    expect(screen.getByText(/已保存到你的个人笔记/)).toBeTruthy();
    expect(within(radar).queryByText(/捕获 Bug/)).toBeNull();
    const clearedChip = within(radar).getByText(/已清除/).closest('[data-cleared]');
    expect(clearedChip?.getAttribute('data-cleared')).toBe('true');
    expect(clearedChip?.textContent).toContain(diagnosis.bug_name);
    expect(within(radar).queryByText(/另一组练习的误区/)).toBeNull();
    expect(api.post.mock.calls.filter(([url]) => url === submitUrl)).toHaveLength(1);
  });

  it('没有题库 ID 时使用题目快照，诊断暂不可用时仍可查看解析并重试', async () => {
    mockGrade(false, null);
    api.post.mockResolvedValueOnce({ data: { exam_id: examId } })
      .mockRejectedValueOnce(apiError(503, bug))
      .mockResolvedValueOnce({ data: diagnosis });

    await submitPractice(wrongAnswer);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('暂时无法生成读心诊断。');
    const request = api.post.mock.calls.find(([url]) => url === diagnoseUrl)?.[1];
    expect(request?.question_id).toBeUndefined();
    expect(request).toMatchObject({
      question_text: questionText,
      user_answer: wrongAnswer,
      exam_id: examId,
      position: 1,
    });
    const details = screen.getByText(analysis).closest('details');
    expect(details?.open).toBe(false);
    fireEvent.click(screen.getByText(/查看传统详细解析/));
    expect(details?.open).toBe(true);
    expect(screen.queryByRole('button', { name: /懂了，10 秒换壳再考我一次/ })).toBeNull();

    fireEvent.click(within(alert).getByRole('button', { name: '重试' }));
    expect(await screen.findByText(diagnosis.mind_read)).toBeTruthy();
    expect(api.post.mock.calls.map(([url]) => url)).toEqual([submitUrl, diagnoseUrl, diagnoseUrl]);
  });

  it('答对原题时保留解析，不触发错因诊断或显示雷达', async () => {
    mockGrade(true);
    api.post.mockResolvedValue({ data: { exam_id: examId } });

    await submitPractice(correctAnswer);

    expect(screen.getByText(analysis).closest('details')).toBeNull();
    expect(screen.queryByText(/小宇读心诊断/)).toBeNull();
    expect(screen.queryByText(/思维 Bug 雷达/)).toBeNull();
    expect(api.post.mock.calls.map(([url]) => url)).toEqual([submitUrl]);
  });
});
