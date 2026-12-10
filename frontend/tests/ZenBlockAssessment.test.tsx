import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ZenBlockAssessment } from '@/components/ZenBlockAssessment';
import { StagePitfallArchive } from '@/components/stages/StagePitfallArchive';
import { useZenBlockAssessment } from '@/hooks/useZenBlockAssessment';
import { setLocale } from '@/i18n';
import type { ProjectLearning } from '@/lib/projectLearning';
import type { BlockAssessment, EnsureBlockProjectResponse, LearningBlock } from '@/types/knowledgeBuilder';

const { api, blockAssessment, ensureBlockProject } = vi.hoisted(() => ({
  api: { get: vi.fn(), post: vi.fn() },
  blockAssessment: vi.fn(),
  ensureBlockProject: vi.fn(),
}));

vi.mock('@/lib/api', () => ({ default: api, backgroundRequest: { background: true } }));
vi.mock('@/lib/knowledgeBuilderApi', () => ({ blockAssessment, ensureBlockProject }));
vi.mock('@/store/useAuthStore', () => ({
  useAuthStore: (select: (state: { user: { id: number } }) => unknown) => select({ user: { id: 7 } }),
}));

const tree = { id: 'finance-build' };
const block: LearningBlock = {
  id: 8, code: 'B-8', short_title: '久期与利率风险', narrative_summary: '根据回款时点判断久期。',
  core_question: '现金流时点如何影响久期？', structure_type: '', intra_lines: [], layer: 1,
  contraction_group: '', is_entry_block: true, node_shape: {}, order: 1,
  steps: [
    { id: 81, step_index: 1, step_title: '票息与回款时点', step_role: '', branch_condition: '', intra_lines: [],
      step_atoms: [{ atom: 11, membership_type: 'core', position: 1 }] },
    { id: 82, step_index: 2, step_title: '期限与价格敏感性', step_role: '', branch_condition: '', intra_lines: [],
      step_atoms: [{ atom: 12, membership_type: 'core', position: 1 }] },
  ],
};
const project: ProjectLearning = {
  project_id: 17, name: '金融学复习', status: 'active', revision: 3, server_time: '', conversation_id: 'finance-chat',
  instructions: '', planning_enabled: true, reminders_enabled: false, resources: [], current_stage: '', feedback: '',
  next_action: '', pending_plan: {}, plan: {}, followup_at: null, followup_text: '', resume_at: null, events: [],
  knowledge: {
    version_id: 19, algorithm: '', builder: { build_id: tree.id }, path: null, recommendations: [],
    nodes: [{ id: 'kb_8', title: block.short_title, outcome: block.narrative_summary, prerequisites: [],
      builder_block_ids: [block.id], citation: { resource_id: 1, revision: 1, quote: '', url: '', title: '', read_at: '' } }],
  },
};
const activePath = { version_id: 19, targets: ['kb_8'], depth: 'apply' } as const;
const boundProject: EnsureBlockProjectResponse = {
  project_id: project.project_id, project_name: project.name, status: 'active', conversation_id: project.conversation_id,
  block_id: block.id, atom_id: 11, bot_id: 1,
};

const questions = [
  { id: 101, examId: 501, atomId: 11, atomName: '票息与久期', text: '同期限的两张债券，哪张利率风险更高？',
    correct: '低票息债券', wrong: '高票息债券', explanation: '票息越高，回款通常越早，久期越短。' },
  { id: 102, examId: 502, atomId: 12, atomName: '到期期限与价格', text: '若其余条件相同，哪张零息债券更敏感？',
    correct: '五年期零息债券', wrong: '一年期零息债券', explanation: '零息债券回款越晚，价格对利率变化越敏感。' },
];
const diagnosis = {
  bug_id: 'duration-payment-timing', bug_name: '把高票息当成高利率风险', challenge_id: 62,
  mind_read: '你把票息高当成了价格对利率更敏感的信号。',
  old_mental_model: '票息越高 → 利率风险越大',
  correct_boundary: '现金流收得越早 → 久期越短',
  anti_pitfall_rule: '先看回款时点，再判断利率风险。', cleared: false, note_saved: false,
  rematch: {
    question: '两笔五年期借款，一笔按年回款，一笔到期一次还清，哪笔久期更长？',
    options: [
      { key: 'A', text: '按年回款的借款', is_correct: false, feedback: '已回款现金不再受利率影响。' },
      { key: 'B', text: '到期一次还清的借款', is_correct: true, feedback: '回款越晚，久期越长。' },
    ],
  },
};

function mockAssessment(saved: [number, string][] = [], reviewDueAt: string | null = '2026-12-13T09:00:00Z') {
  const answers = new Map(saved);
  const snapshot = (): BlockAssessment => {
    const complete = questions.every(question => answers.has(question.id));
    const correctCount = questions.filter(question => answers.get(question.id) === question.correct).length;
    return {
      id: 91, block_id: block.id, mode: 'objective', complete, passed: complete && correctCount === questions.length,
      accuracy: complete ? correctCount / questions.length : null,
      review_due_at: complete && correctCount === questions.length ? reviewDueAt : null,
      items: questions.map(question => {
        const answer = answers.get(question.id);
        const taskId = `task-${question.id}`;
        return {
          task_id: taskId, atom_id: question.atomId, atom_name: question.atomName, membership_type: 'core', q_type: 'objective',
          task: {
            id: taskId, stage_id: 'kb_8', title: question.atomName, instructions: '', node_id: 'kb_8', version_id: 19,
            purpose: 'diagnostic', response_type: 'objective', status: answer ? 'completed' : 'ready',
            exam_id: answer ? question.examId : null, assistance: 'independent', review_due_at: null,
            summary: answer ? { total_score: Number(answer === question.correct), max_score: 1, graded_count: 1, total_questions: 1 } : null,
            payload: {
              practice_id: `practice-${question.id}`, title: question.atomName,
              questions: [{ id: question.id, text: question.text, q_type: 'objective', options: { A: question.correct, B: question.wrong, C: '', D: '' } }],
            },
          },
        };
      }),
    };
  };
  api.post.mockImplementation(async (url: string, payload) => {
    if (url === '/quizzes/misconceptions/diagnose/') return { data: diagnosis };
    if (url === '/quizzes/misconceptions/resolve/') return { data: {
      active_bugs: [], cleared_bugs: [{ bug_id: diagnosis.bug_id, bug_name: diagnosis.bug_name }],
      note_saved: true, anti_pitfall_rule: diagnosis.anti_pitfall_rule,
    } };
    if (url !== '/quizzes/submit-exam/') throw new Error(`Unexpected POST ${url}`);
    const { question_id: questionId, answer } = payload.answers[0];
    const question = questions.find(item => item.id === questionId);
    if (!question) throw new Error(`Unexpected question ${questionId}`);
    answers.set(question.id, answer);
    return { data: { exam_id: question.examId } };
  });
  api.get.mockImplementation(async (url: string) => {
    const question = questions.find(item => url === `/quizzes/exams/${item.examId}/`);
    if (!question || !answers.has(question.id)) throw new Error(`Unexpected GET ${url}`);
    const answer = answers.get(question.id);
    const correct = answer === question.correct;
    return { data: {
      status: 'completed', total_score: Number(correct), max_score: 1, graded_count: 1, total_questions: 1,
      correct_count: Number(correct), results: [{
        position: 1, status: 'graded', score: Number(correct), max_score: 1, question_id: question.id,
        question_text: question.text, user_answer: correct ? 'A' : 'B', is_correct: correct, correct_answer: 'A',
        feedback: '', analysis: question.explanation,
      }],
    } };
  });
  blockAssessment.mockImplementation(async () => ({
    assessment: snapshot(), preparation: null,
    pitfalls: questions.filter(question => answers.has(question.id) && answers.get(question.id) !== question.correct).map(question => ({
      id: question.examId, title: `${block.code} · ${question.atomName}`, body: question.explanation,
    })),
  }));
}

function renderAssessment({ withActivePath = false } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const onReturnToGraph = vi.fn();
  const onReviewWeakness = vi.fn();
  const path = { ...activePath, targets: [...activePath.targets] };
  const currentProject = withActivePath ? {
    ...project,
    plan: {
      knowledge_path: path,
      stages: [{ id: 'kb_8', title: block.short_title, outcome: block.narrative_summary, task: '', prerequisites: [],
        sources: [], knowledge_nodes: ['kb_8'] }],
    },
    knowledge: { ...project.knowledge!, path },
  } : project;
  function AssessmentStage() {
    const flow = useZenBlockAssessment({ tree, block, project: currentProject, projectId: project.project_id, atomId: 11, skippedLearning: true });
    return <>
      <StagePitfallArchive pitfalls={flow.pitfalls} />
      <ZenBlockAssessment {...flow.view} onReturnToGraph={onReturnToGraph} onReviewWeakness={onReviewWeakness} />
    </>;
  }
  render(<QueryClientProvider client={client}><AssessmentStage /></QueryClientProvider>);
  return { onReturnToGraph, onReviewWeakness };
}

beforeEach(() => {
  vi.resetAllMocks();
  setLocale('zh-CN');
  ensureBlockProject.mockResolvedValue(boundProject);
});

afterEach(cleanup);

describe('Zen 本块检测', () => {
  it('未采用路径时静默绑定、自动出第一题，在同一画布完成作答并回图谱', async () => {
    mockAssessment();
    blockAssessment.mockResolvedValueOnce({ assessment: null, preparation: { status: 'pending', error: '' }, pitfalls: [] });
    let finishBinding!: (bound: EnsureBlockProjectResponse) => void;
    ensureBlockProject.mockImplementation(() => new Promise<EnsureBlockProjectResponse>(resolve => { finishBinding = resolve; }));
    const { onReturnToGraph } = renderAssessment();

    expect(await screen.findByText('正在为你准备本块检测题…')).toBeTruthy();
    await waitFor(() => expect(ensureBlockProject).toHaveBeenCalledWith(tree.id, block.id, expect.objectContaining({ project_id: project.project_id })));
    expect(blockAssessment).not.toHaveBeenCalled();
    expect(screen.queryByText(/采用包含此知识块的学习路径|题型模式/)).toBeNull();
    await act(async () => finishBinding(boundProject));

    const [first, second] = questions;
    expect(await screen.findByText(first.text)).toBeTruthy();
    expect(screen.queryByText(second.text)).toBeNull();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByText('A.').classList.contains('whitespace-nowrap')).toBe(true);
    expect(blockAssessment).toHaveBeenNthCalledWith(1, tree.id, block.id, expect.objectContaining({ action: 'generate', mode: 'objective', project_id: project.project_id }));
    expect(blockAssessment).toHaveBeenNthCalledWith(2, tree.id, block.id, { action: 'read', project_id: project.project_id });
    fireEvent.click(screen.getByRole('button', { name: new RegExp(first.correct) }));
    await waitFor(() => expect(api.post.mock.calls.find(([url]) => url === '/quizzes/submit-exam/')?.[1]).toMatchObject({
      learning_task_id: `task-${first.id}`, answers: [{ question_id: first.id, answer: first.correct }],
    }));
    expect(await screen.findByText(first.explanation, { exact: false })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /下一题/ }));
    expect(await screen.findByText(second.text)).toBeTruthy();
    expect(screen.queryByText(first.text)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: new RegExp(second.correct) }));
    fireEvent.click(await screen.findByRole('button', { name: /查看结算/ }));

    expect(await screen.findByText(/72\s*小时后.*10\s*秒闭卷回血/)).toBeTruthy();
    expect(screen.getByText('跳级通关')).toBeTruthy();
    expect(screen.getByText('100%')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /返回图谱，点亮本块并解锁下一块/ }));
    expect(onReturnToGraph).toHaveBeenCalledTimes(1);
  });

  it('答错留在原题，自动归档错因，可在同一题换壳再战，未通过时可只补薄弱幕', async () => {
    mockAssessment();
    const { onReviewWeakness } = renderAssessment({ withActivePath: true });
    const [first, second] = questions;
    fireEvent.click(await screen.findByRole('button', { name: new RegExp(first.wrong) }));

    expect(await screen.findByText(diagnosis.old_mental_model)).toBeTruthy();
    expect(screen.getByText(diagnosis.correct_boundary)).toBeTruthy();
    expect(screen.getByRole('button', { name: new RegExp(first.correct) }).getAttribute('data-result')).toBe('correct');
    expect(screen.getByRole('button', { name: new RegExp(first.wrong) }).getAttribute('data-result')).toBe('wrong');
    expect(screen.queryByText('C.')).toBeNull();
    expect(screen.getByText(first.text)).toBeTruthy();
    expect(screen.queryByText(second.text)).toBeNull();
    const archive = await screen.findByRole('button', { name: /防坑档案\s*1$/ });
    fireEvent.click(archive);
    const archiveDrawer = screen.getByRole('dialog', { name: /自动防坑档案/ });
    expect(within(archiveDrawer).getByText(`${block.code} · ${first.atomName}`)).toBeTruthy();
    fireEvent.click(within(archiveDrawer).getByRole('button', { name: '关闭' }));
    expect(ensureBlockProject).not.toHaveBeenCalled();
    expect(api.post.mock.calls.find(([url]) => url === '/quizzes/misconceptions/diagnose/')?.[1]).toMatchObject({
      question_id: first.id, exam_id: first.examId, user_answer: 'B', project_id: project.project_id,
    });

    fireEvent.click(screen.getByRole('button', { name: /10 秒换壳再(?:战|考)/ }));
    expect(screen.getByText(diagnosis.rematch.question)).toBeTruthy();
    expect(screen.getByText(first.text)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /到期一次还清的借款/ }));
    expect(await screen.findByText(diagnosis.anti_pitfall_rule)).toBeTruthy();
    expect(api.post.mock.calls.find(([url]) => url === '/quizzes/misconceptions/resolve/')?.[1]).toMatchObject({
      exam_id: first.examId, option_key: 'B', save_note: true,
    });

    fireEvent.click(screen.getByRole('button', { name: /下一题/ }));
    fireEvent.click(await screen.findByRole('button', { name: new RegExp(second.correct) }));
    fireEvent.click(await screen.findByRole('button', { name: /查看结算/ }));
    const review = await screen.findByRole('button', { name: /只补这 1 幕漏洞/ });
    expect(screen.getByText(first.atomName, { exact: false })).toBeTruthy();
    fireEvent.click(review);
    expect(onReviewWeakness).toHaveBeenCalledTimes(1);
    expect(onReviewWeakness).toHaveBeenCalledWith(first.atomId);
  });

  it('历史通过记录没有复习安排时仍可回图谱', async () => {
    mockAssessment(questions.map(question => [question.id, question.correct]), null);
    renderAssessment({ withActivePath: true });

    expect(await screen.findByRole('heading', { name: '本块已初通' })).toBeTruthy();
    expect(screen.queryByText(/72 小时后图谱将提醒/)).toBeNull();
    expect(screen.getByRole('button', { name: /返回图谱，点亮本块并解锁下一块/ })).toBeTruthy();
  });

  it('恢复已有进度时直接进入第一道未完成的题目', async () => {
    const [first, second] = questions;
    mockAssessment([[first.id, first.wrong]]);
    renderAssessment({ withActivePath: true });

    expect(await screen.findByText(second.text)).toBeTruthy();
    expect(screen.queryByText(first.text)).toBeNull();
    expect(screen.getByRole('button', { name: /防坑档案\s*1$/ })).toBeTruthy();
    expect(api.post.mock.calls.filter(([url]) => url === '/quizzes/submit-exam/')).toHaveLength(0);
  });

  it('专项诊断暂不可用时原地展示关键解析，继续下一题仍可用', async () => {
    mockAssessment();
    const post = api.post.getMockImplementation()!;
    api.post.mockImplementation((url: string, payload) => {
      if (url === '/quizzes/misconceptions/diagnose/') throw new Error('Diagnosis unavailable');
      return post(url, payload);
    });
    renderAssessment({ withActivePath: true });
    const [first, second] = questions;
    fireEvent.click(await screen.findByRole('button', { name: new RegExp(first.wrong) }));

    expect(await screen.findByText(first.explanation)).toBeTruthy();
    expect(screen.getByText(first.text)).toBeTruthy();
    expect(await screen.findByRole('button', { name: /防坑档案\s*1$/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /下一题/ }));
    expect(await screen.findByText(second.text)).toBeTruthy();
  });
});
