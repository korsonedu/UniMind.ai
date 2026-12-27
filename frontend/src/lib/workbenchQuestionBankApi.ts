import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  ProjectQuestionBankDetail, ProjectQuestionBankSummary, ProjectQuestionExamDetail,
  ProjectQuestionItemDetail, QuestionAnswerResponse, QuestionAnswerValue,
} from '@/types/workbench';
import api from './api';
import { workbenchRequest } from './workbenchRequest';
import { queryKeys } from './queryKeys';

const banksUrl = (projectId: number) => `/ai/projects/${projectId}/question-banks/`;
const bankUrl = (projectId: number, bankId: string) => `${banksUrl(projectId)}${bankId}/`;
const aiWrite = { timeout: 180_000 };

export type QuestionBankCreate = { source_ids: string[]; answer_source_ids?: string[]; title?: string };
type QuestionBankPatch = { title?: string; action?: 'retry' | 'reset_progress' };
export type QuestionItemPatch = Partial<Pick<ProjectQuestionItemDetail,
  'prompt' | 'material_stem' | 'question_type' | 'options' | 'correct_answer' | 'explanation' | 'section_title' | 'number_label'
> & Pick<ProjectQuestionItemDetail['progress'], 'is_favorite' | 'user_note'>>;
type QuestionAnswer = { answer: QuestionAnswerValue; self_correct?: boolean };
type ExamSubmission = { paper_id: string; duration_seconds: number; answers: { item_id: string; answer: string | string[] }[] };

export function isQuestionBankProcessing(bank: ProjectQuestionBankSummary) {
  return bank.status === 'pending' || bank.status === 'processing';
}

export function useWorkbenchQuestionBanks(projectId: number) {
  const client = useQueryClient();
  const key = queryKeys.workbench.questionBanks(projectId);
  const url = banksUrl(projectId);
  const list = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) => (await api.get<{ project_id: number; banks: ProjectQuestionBankSummary[] }>(url, { signal })).data.banks,
    refetchInterval: query => query.state.data?.some(isQuestionBankProcessing) ? 2500 : false,
  });
  const upsert = async (bank: ProjectQuestionBankSummary) => {
    await client.cancelQueries({ queryKey: key });
    client.setQueryData<ProjectQuestionBankSummary[]>(key, previous => previous?.some(row => row.id === bank.id)
      ? previous.map(row => row.id === bank.id ? bank : row) : [bank, ...(previous ?? [])]);
    void client.invalidateQueries({ queryKey: key });
  };

  const create = useMutation({
    mutationFn: async (body: QuestionBankCreate) => (await api.post<ProjectQuestionBankSummary>(url, body, aiWrite)).data,
    onSuccess: upsert,
  });
  const patch = useMutation({
    mutationFn: async ({ id, body }: { id: string; body: QuestionBankPatch }) =>
      (await api.patch<ProjectQuestionBankSummary>(bankUrl(projectId, id), body)).data,
    onSuccess: async bank => {
      await upsert(bank);
      void client.invalidateQueries({ queryKey: queryKeys.workbench.questionBank(projectId, bank.id) });
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete(bankUrl(projectId, id)),
    onSuccess: async (_response, id) => {
      await client.cancelQueries({ queryKey: key });
      client.setQueryData<ProjectQuestionBankSummary[]>(key, previous => previous?.filter(row => row.id !== id));
      client.removeQueries({ queryKey: queryKeys.workbench.questionBank(projectId, id) });
      void client.invalidateQueries({ queryKey: key });
    },
  });
  return { list, create, patch, remove };
}

type Paper = { id: string; items: ProjectQuestionItemDetail[] };

export function useWorkbenchQuestionBank(projectId: number, bankId: string, paperId?: string) {
  const client = useQueryClient();
  const key = queryKeys.workbench.questionBank(projectId, bankId);
  const url = bankUrl(projectId, bankId);
  const itemUrl = (id: string) => `${url}items/${id}/`;
  const detail = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) => (await api.get<ProjectQuestionBankDetail>(url, { signal })).data,
    refetchInterval: ({ state: { data } }) => data && isQuestionBankProcessing(data) ? 2500 : false,
  });
  const update = async (change: (bank: ProjectQuestionBankDetail) => ProjectQuestionBankDetail) => {
    await client.cancelQueries({ queryKey: key });
    client.setQueryData<ProjectQuestionBankDetail>(key, bank => bank && change(bank));
    void client.invalidateQueries({ queryKey: key });
    void client.invalidateQueries({ queryKey: queryKeys.workbench.questionBanks(projectId) });
  };
  const updateItem = (id: string, change: (item: ProjectQuestionItemDetail) => ProjectQuestionItemDetail) =>
    update(bank => ({ ...bank, items: bank.items.map(item => item.id === id ? change(item) : item) }));

  const answer = useMutation({
    mutationFn: async ({ id, body }: { id: string; body: QuestionAnswer }) =>
      workbenchRequest<QuestionAnswerResponse>(`${itemUrl(id)}answer/`, body),
    onSuccess: result => updateItem(result.item_id, item => ({
      ...item, progress: result.progress, correct_answer: result.correct_answer, explanation: result.explanation,
    })),
  });
  const edit = useMutation({
    mutationFn: async ({ id, body }: { id: string; body: QuestionItemPatch }) =>
      (await api.patch<ProjectQuestionItemDetail>(itemUrl(id), body)).data,
    onSuccess: item => updateItem(item.id, () => item),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete(itemUrl(id)),
    onSuccess: (_response, id) => update(bank => ({ ...bank, items: bank.items.filter(item => item.id !== id) })),
  });
  const resumeExam = useQuery({
    queryKey: [...key, 'resume', paperId],
    enabled: !!paperId, gcTime: 0, staleTime: Infinity,
    queryFn: async ({ signal }) => (await api.get<{ paper?: Paper; attempt?: ProjectQuestionExamDetail }>(
      url + 'exam-submit/', { signal, params: { paper_id: paperId } })).data,
  });
  const startExam = useMutation({
    mutationFn: async () => (await api.post<Paper>(
      url + 'exam-submit/', { start_exam: true })).data,
  });
  const submitExam = useMutation({
    mutationFn: async (body: ExamSubmission) =>
      workbenchRequest<ProjectQuestionExamDetail>(`${url}exam-submit/`, body),
    onSuccess: exam => update(bank => ({ ...bank, recent_exams: [exam, ...bank.recent_exams.filter(row => row.id !== exam.id)].slice(0, 5) })),
  });
  const reset = useMutation({
    mutationFn: async () => (await api.patch<ProjectQuestionBankSummary>(url, { action: 'reset_progress' })).data,
    onSuccess: async () => {
      await client.cancelQueries({ queryKey: key });
      await Promise.all([
        client.invalidateQueries({ queryKey: key }),
        client.invalidateQueries({ queryKey: queryKeys.workbench.questionBanks(projectId) }),
      ]);
    },
  });
  return { detail, answer, edit, remove, resumeExam, startExam, submitExam, reset };
}

export async function downloadQuestionBank(projectId: number, bank: ProjectQuestionBankSummary, format: 'json' | 'markdown') {
  const { data } = await api.get<Blob>(`${bankUrl(projectId, bank.id)}export/?format=${format}`, { responseType: 'blob' });
  const url = URL.createObjectURL(data);
  const link = document.createElement('a');
  link.href = url;
  link.download = `${bank.title}.${format === 'json' ? 'json' : 'md'}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
