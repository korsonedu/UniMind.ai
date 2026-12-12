import api from '@/lib/api';

export type StageSignalContext = {
  buildId: string;
  atomId: number;
  projectId: number;
  blockId: number;
  lessonVersion: number;
};

export type ArchivedStagePitfall = { id: number; title: string; body: string };

export type StageReviewQuestion =
  | { kind: 'choice'; prompt: string; options: { id: string; label: string }[] }
  | {
      kind: 'sort';
      prompt: string;
      buckets: { id: string; title: string; sub: string }[];
      items: { id: string; label: string }[];
    };

export type StageReviewAnswer = { option_id: string } | { placements: Record<string, string> };

export type StageSignalsResponse = {
  review_status: 'unscheduled' | 'scheduled' | 'due' | 'mastered';
  review_due_at: string | null;
  review_question?: StageReviewQuestion;
  review_outcome?: 'incorrect' | 'correct';
  pitfalls: ArchivedStagePitfall[];
};

export type StageSignalPayload =
  | { action: 'start' }
  | { action: 'explore' }
  | {
      action: 'complete';
      stage_index: number;
      stage_id?: string;
      choices: {
        prediction_id?: string;
        reason_id?: string;
        transfer_option_id?: string;
        trap_segment_id?: string;
        preset_index?: number;
        placements?: Record<string, string>;
        answer_id?: string;
        block_ids?: string[];
      };
    }
  | { action: 'pitfall'; stage_index: number; stage_id?: string; source: 'reason' | 'trap' | 'answer' | 'decoy'; item_id: string }
  | ({ action: 'answer_review' } & StageReviewAnswer);

function stageSignalRequest(context: StageSignalContext) {
  return {
    url: '/knowledge-builder/' + encodeURIComponent(context.buildId) + '/atoms/' + context.atomId + '/micro-lesson/stage-signal/',
    fields: { project_id: context.projectId, block_id: context.blockId, lesson_version: context.lessonVersion },
  };
}

export async function getStageSignals(context: StageSignalContext, signal?: AbortSignal) {
  const { url, fields } = stageSignalRequest(context);
  const { data } = await api.get<StageSignalsResponse>(url, { params: fields, signal });
  return data;
}

export async function postStageSignal(context: StageSignalContext, payload: StageSignalPayload) {
  const { url, fields } = stageSignalRequest(context);
  const { data } = await api.post<StageSignalsResponse>(url, { ...fields, ...payload });
  return data;
}
