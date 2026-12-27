import api, { backgroundRequest } from './api';
import { activeWorkspace } from './activeWorkspace';
import { getServerOrigin } from './serverConfig';
import { useExamActivityStore } from '@/store/useExamActivityStore';
import { useAuthStore } from '@/store/useAuthStore';

const prefix = () => ['learning', getServerOrigin(), useAuthStore.getState().user?.id, activeWorkspace(), ''].join(':');

function store(key: string, value?: string) {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch { /* The original request still works without local persistence. */ }
}

export async function saveCompletion(courseId: number) {
  const key = prefix() + 'video:' + courseId;
  let event = crypto.randomUUID() as string;
  try { event = localStorage.getItem(key) || event; } catch { /* Use the new event. */ }
  store(key, event);
  await api.post(`/courses/${courseId}/progress/`, { is_finished: true, event_id: event }, backgroundRequest);
  store(key);
}

export async function submitPractice(submissionId: string, answers: unknown[]) {
  const key = prefix() + 'exam:' + submissionId;
  store(key, submissionId);
  try {
    const response = await api.post('/quizzes/submit-exam/', { answers, submission_id: submissionId }, backgroundRequest);
    store(key);
    return response;
  } catch (error) {
    const status = (error as { response?: { status?: number } }).response?.status;
    if (status && status < 500 && status !== 409) store(key);
    else {
      const saved = await api.get(`/quizzes/submissions/${submissionId}/`, backgroundRequest).catch(() => null);
      if (saved?.data.exam_id) {
        store(key);
        return saved;
      }
    }
    throw error;
  }
}

export function flushLearningReceipts() {
  const scope = prefix();
  let keys: string[];
  try { keys = Object.keys(localStorage); } catch { return; }
  for (const key of keys.filter(key => key.startsWith(scope))) {
    const [kind, id] = key.slice(scope.length).split(':');
    if (kind === 'video') void saveCompletion(Number(id)).catch(() => {});
    if (kind === 'exam') void api.get(`/quizzes/submissions/${id}/`, backgroundRequest).then(({ data }) => {
      if (prefix() !== scope || !localStorage.getItem(key)) return;
      useExamActivityStore.getState().start({ examId: data.exam_id, total: data.answers.length });
      store(key);
    }).catch(error => {
      if (error.response?.status === 404) store(key);
    });
  }
}
