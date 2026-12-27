import type { LearningWorkspace } from '@/components/LearningWorkspace';
import { createContext, useContext } from 'react';

/** Context for reply-type action cards to trigger a chat message send */
export type CardReply = { message_id: number; card: number; option: number };
export const AgentReplyContext = createContext<{
  mobileLearning?: LearningWorkspace;
  onReply?: (value: string) => void;
  quoteMessage?: (quote: string) => void;
  selection?: {
    ids: number[] | null;
    toggle: (id: number) => void;
    start: (id: number, share: boolean) => void;
  };
  singleChoice?: { selected?: number; send: (text: string, option: number) => Promise<void> };
  projectId?: number | null;
  conversationId?: string;
}>({});
export const useAgentReply = () => useContext(AgentReplyContext);
