import { createContext, useContext } from 'react';

/** Context for reply-type action cards to trigger a chat message send */
export type CardReply = { message_id: number; card: number; option: number };
export const AgentReplyContext = createContext<{
  onReply?: (value: string) => void;
  singleChoice?: { selected?: number; send: (text: string, option: number) => Promise<void> };
  projectId?: number | null;
  conversationId?: string;
}>({});
export const useAgentReply = () => useContext(AgentReplyContext);
