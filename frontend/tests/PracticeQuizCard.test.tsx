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

describe('随堂练习', () => {
  it.each([true, false])('保留解析且只提交正常批改请求（答对 %s）', async correct => {
    mockGrade(correct);
    api.post.mockResolvedValue({ data: { exam_id: examId } });

    await submitPractice(correct ? correctAnswer : wrongAnswer);

    expect(screen.getByText(analysis).closest('details')).toBeNull();
    expect(screen.queryByText(/小宇读心诊断/)).toBeNull();
    expect(screen.queryByText(/思维 Bug 雷达/)).toBeNull();
    expect(api.post.mock.calls.map(([url]) => url)).toEqual([submitUrl]);
  });
});
