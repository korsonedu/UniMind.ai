import type { VisualData } from '@/pages/xiaoyu/visuals';
import type { LearningWorkspace } from '@/components/LearningWorkspace';
import { createContext, useContext } from 'react';

/** Context for reply-type action cards to trigger a chat message send */
export type CardReply = { message_id: number; card: number; option: number };
export const AgentReplyContext = createContext<{
  boardText?: string;
  boardStep?: number;
  chooseBoardStep?: (step: number | null) => void;
  chooseLessonStep?: (message: number, step: number | null) => void;
  explainStep?: (message: number, text: string, prerequisite: boolean) => void;
  presenting?: boolean;
  markImportant?: (id: number, important: boolean) => void;
  revise?: (message: number, action: 'edit' | 'explain' | 'regenerate', text: string) => void;
  locate?: (id: number, conversation?: string, quote?: string) => void;
  mobileLearning?: LearningWorkspace;
  onReply?: (value: string) => void;
  quoteMessage?: (quote: string, message?: number) => void;
  selection?: {
    ids: number[] | null;
    toggle: (id: number) => void;
    start: (id: number, share: boolean, notes?: boolean) => void;
  };
  singleChoice?: { selected?: number; send: (text: string, option: number) => Promise<void> };
  projectId?: number | null;
  conversationId?: string;
}>({});
export const useAgentReply = () => useContext(AgentReplyContext);

export function taskCardLink(card: VisualData) {
  if (card.type !== 'data_card') return;
  const link = (card.payload.cta as { link?: string } | undefined)?.link;
  return typeof link === 'string' && link.startsWith('/xiaoyu?project=') && link.includes('&learning_task=') ? link : undefined;
}
