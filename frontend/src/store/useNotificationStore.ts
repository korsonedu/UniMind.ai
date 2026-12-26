import { create } from 'zustand';
import api, { backgroundRequest } from '@/lib/api';

interface Notification {
  id: number;
  ntype: string;
  title: string;
  content: string;
  link?: string;
  is_read: boolean;
  created_at: string;
}

interface NotificationState {
  notifications: Notification[];
  unreadCount: number;
  fetchNotifications: () => Promise<void>;
  fetchUnreadCount: () => Promise<void>;
  markAsRead: (id?: number) => Promise<boolean>;
  clearAll: () => Promise<boolean>;
  reset: () => void;
  failed: boolean;
}

let session = 0;
let listRequest = 0;
let countRequest = 0;

export const useNotificationStore = create<NotificationState>((set, get) => ({
  notifications: [],
  unreadCount: 0,
  failed: false,
  reset: () => {
    session++; listRequest++; countRequest++;
    set({ notifications: [], unreadCount: 0, failed: false });
  },
  fetchNotifications: async () => {
    const request = ++listRequest;
    try {
      const res = await api.get('/notifications/', backgroundRequest);
      if (request === listRequest) set({ notifications: res.data, failed: false });
    } catch { if (request === listRequest) set({ failed: true }); }
  },
  fetchUnreadCount: async () => {
    const request = ++countRequest;
    try {
      const res = await api.get('/notifications/unread-count/', backgroundRequest);
      if (request === countRequest) set({ unreadCount: res.data.unread_count });
    } catch (e) { console.error('fetchUnreadCount failed', e); }
  },
  markAsRead: async (id) => {
    const owner = session;
    try {
      const url = id ? `/notifications/read/${id}/` : '/notifications/read/';
      await api.post(url);
      if (owner !== session) return false;
      listRequest++;
      set(state => ({
        notifications: state.notifications.map(n =>
          (!id || n.id === id) && !n.is_read ? { ...n, is_read: true } : n
        ),
        unreadCount: id ? state.unreadCount : 0,
      }));
      void get().fetchUnreadCount();
      return true;
    } catch (e) { console.error('markAsRead failed', e); return false; }
  },
  clearAll: async () => {
    const owner = session;
    try {
      await api.delete('/notifications/clear/');
      if (owner !== session) return false;
      get().reset();
      return true;
    } catch { return false; }
  },
}));
