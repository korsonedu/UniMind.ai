import type { ApiClient } from './api';

export type VideoRescueMode = 'full' | 'quiz_only';

export interface VideoRescueRequest {
  video_title: string;
  video_url: string;
  video_key: string;
  start_sec: number;
  end_sec: number;
  transcript_window: string;
  mode: VideoRescueMode;
  project_id?: number | null;
}

export interface VideoRescueOption {
  key: string;
  text: string;
  is_correct: boolean;
  nudge: string;
}

export interface VideoRescueLesson {
  range_label: string;
  concept_title: string;
  analogy: string;
  flow_steps: [string, string, string];
  quick_check: {
    question: string;
    options: [VideoRescueOption, VideoRescueOption];
  };
  summary_markdown: string;
}

export function requestVideoRescue(
  api: ApiClient,
  input: VideoRescueRequest,
  signal?: AbortSignal,
): Promise<VideoRescueLesson> {
  return api.request<VideoRescueLesson>('/api/ai/video-rescue/', {
    method: 'POST',
    body: input,
    signal,
  });
}
