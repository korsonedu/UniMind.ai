import type { ApiClient } from './api';
import type { ActiveVideoDescriptor } from '../shared/types';

interface VideoRescueNote {
  video: ActiveVideoDescriptor;
  seconds: number;
  projectId: number | null;
  conceptTitle: string;
  summaryMarkdown: string;
}

function formatTime(seconds: number): string {
  const hours = Math.floor(seconds / 3600);
  const minutes = String(Math.floor(seconds / 60) % 60).padStart(2, '0');
  const remainder = String(seconds % 60).padStart(2, '0');
  return hours ? `${hours}:${minutes}:${remainder}` : `${minutes}:${remainder}`;
}

function videoTimeUrl(video: ActiveVideoDescriptor, seconds: number): string {
  if (video.platform === 'youtube') {
    const url = new URL('https://www.youtube.com/watch');
    url.searchParams.set('v', video.external_id);
    url.searchParams.set('t', `${seconds}s`);
    return url.href;
  }

  const url = new URL(video.url);
  if (video.platform === 'bilibili' && video.part > 1) {
    url.searchParams.set('p', String(video.part));
  }
  url.searchParams.set('t', String(seconds));
  return url.href;
}

export async function saveVideoRescueNote(api: ApiClient, note: VideoRescueNote, signal?: AbortSignal): Promise<void> {
  const seconds = Math.floor(note.seconds);
  const url = videoTimeUrl(note.video, seconds);
  const path = note.projectId === null ? '/api/notes/items/' : `/api/ai/projects/${note.projectId}/notes/`;
  await api.request<{ id: number }>(path, {
    method: 'POST',
    body: {
      title: note.conceptTitle,
      content: `${note.summaryMarkdown.trim()}\n\n[回到视频 ${formatTime(seconds)}](${url})`,
    },
    signal,
  });
}
