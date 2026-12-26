import { toast } from 'sonner';
import { getLocale, t, useLocale } from '@/i18n';
import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { queryKeys } from '@/lib/queryKeys';
import { Bell, CheckCircle, Info, Brain } from '@phosphor-icons/react';
import { EmptyState } from '@/components/EmptyState';
import { useNotificationStore } from '@/store/useNotificationStore';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { MorphButton, type MorphButtonStatus } from '@/components/ui/morph-button';
import { OdometerNumber } from '@/components/ui/odometer-number';
import { Button } from '@/components/ui/button';
import { ScrollArea } from '@/components/ui/scroll-area';
import { cn } from '@/lib/utils';
import { useNavigate } from 'react-router-dom';
import api, { backgroundRequest } from '@/lib/api';
import { useAuthStore } from '@/store/useAuthStore';
import { useDesktopStore, notifyDesktop } from '@/lib/desktop';

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";

export const NotificationBell = () => {
  useLocale();
  const client = useQueryClient();
  const { failed, notifications, unreadCount, fetchNotifications, markAsRead, clearAll } = useNotificationStore();
  const navigate = useNavigate();
  const [isOpen, setIsOpen] = useState(false);
  const [showClearAlert, setShowClearAlert] = useState(false);
  const [readStatus, setReadStatus] = useState<MorphButtonStatus>('idle');
  const [countPrefix, countSuffix] = t('通知中心 ({0})').split('{0}');
  useEffect(() => {
    if (readStatus !== 'success') return;
    const timer = window.setTimeout(() => setReadStatus('idle'), 900);
    return () => window.clearTimeout(timer);
  }, [readStatus]);
  const userId = useAuthStore(state => state.user?.id);
  const desktopNotifications = useDesktopStore(state => Boolean(window.unimindDesktop && state.state?.preferences.notifications));
  const previousUnread = useRef<number | null>(null);

  const { data: unreadData, isFetching } = useQuery({
    queryKey: [...queryKeys.notifications.unreadCount, userId],
    queryFn: ({ signal }) => api.get('/notifications/unread-count/', { ...backgroundRequest, signal }).then(r => r.data),
    enabled: !!userId,
    refetchInterval: 30000,
    refetchIntervalInBackground: desktopNotifications,
  });

  useEffect(() => {
    previousUnread.current = null;
  }, [userId, desktopNotifications]);

  useEffect(() => {
    if (!desktopNotifications || !userId || isFetching || typeof unreadData?.unread_count !== 'number') return;
    const count = unreadData.unread_count;
    const added = previousUnread.current === null ? 0 : count - previousUnread.current;
    previousUnread.current = count;
    if (added <= 0) return;
    let active = true;
    void api.get('/notifications/', backgroundRequest).then(({ data }) => {
      if (!active || !Array.isArray(data)) return;
      const supportsCategories = useDesktopStore.getState().state?.preferences.notifyLearning !== undefined;
      const latest = (data as typeof notifications).filter(item => !item.is_read).slice(0, added);
      for (const item of latest) {
        const route = supportsCategories && item.link && /^\/(?:xiaoyu|courses|notes|tests)(?:[/?#]|$)/.test(item.link) ? item.link : '/xiaoyu';
        notifyDesktop({ kind: 'learning', title: item.title, body: t('打开 UniMind 查看通知。'), route });
      }
    }).catch(() => { /* The notification center remains available if polling fails. */ });
    return () => { active = false; };
  }, [desktopNotifications, userId, isFetching, unreadData]);

  // Sync React Query data to store (markAsRead still calls fetchUnreadCount internally)
  useEffect(() => {
    if (unreadData?.unread_count !== undefined) {
      useNotificationStore.setState({ unreadCount: unreadData.unread_count });
    }
  }, [unreadData]);

  const handleOpen = (open: boolean) => {
    setIsOpen(open);
    if (open) fetchNotifications();
  };

  const markAllRead = async () => {
    if (readStatus === 'loading' || !unreadCount) return;
    setReadStatus('loading');
    setReadStatus(await markAsRead() ? 'success' : 'error');
  };
  const handleItemClick = async (notif: ReturnType<typeof useNotificationStore.getState>['notifications'][number]) => {
    if (!notif.is_read) await markAsRead(notif.id);
    if (notif.link) {
        if (notif.link.startsWith('/tests?') && notif.link.includes('view_report')) {
          const legacy = new URL(notif.link, window.location.origin);
          const examId = legacy.searchParams.get('exam_id');
          if (examId) {
            navigate(`/tests/results/${examId}`);
            return;
          }
        }
        if (notif.link.startsWith('/')) navigate(notif.link);
        else window.open(notif.link, '_blank', 'noopener,noreferrer');
    }
  };

  const getIcon = (type: string) => {
    switch (type) {
      case 'memorix_reminder': return <Brain className="h-3 w-3 text-muted-foreground" />;
      case 'practice_result': return <CheckCircle className="h-3 w-3 text-emerald-600" />;
      default: return <Info className="h-3 w-3 text-muted-foreground" />;
    }
  };

  return (
    <DropdownMenu open={isOpen} onOpenChange={handleOpen} modal={false}>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" className="um-app-notification-button h-9 w-9 text-muted-foreground hover:bg-muted hover:text-foreground relative" aria-label={unreadCount ? t('通知，{0} 条未读', { 0: unreadCount }) : t('通知')}>
          <Bell className="h-4 w-4" />
          <span aria-hidden="true" data-unread={unreadCount > 0}
            className="um-notification-dot absolute top-2.5 right-2.5 h-2 w-2 rounded-full bg-red-500 border-2 border-background" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="um-app-notifications w-80 p-2 z-[var(--z-dropdown)]">
        <DropdownMenuLabel className="flex items-center justify-between px-3 py-2">
          <span className="text-[13px] font-semibold text-muted-foreground">{countPrefix}<OdometerNumber value={unreadCount} />{countSuffix}</span>
          <div className="flex gap-1">
            {(unreadCount > 0 || readStatus === 'loading' || readStatus === 'success') && (
              <MorphButton variant="ghost" size="sm" status={readStatus} disabled={readStatus === 'success'}
                idleLabel={t('全部已读')} loadingLabel={t('正在标记…')} successLabel={t('已全部标为已读')} errorLabel={t('重试')}
                onClick={event => { event.stopPropagation(); void markAllRead(); }}
                className="h-6 px-2 text-xs font-medium rounded-lg" />
            )}
            <Button
              variant="ghost"
              size="sm"
              disabled={readStatus === 'loading'} onClick={(e) => { e.stopPropagation(); setShowClearAlert(true); }}
              className="h-6 px-2 text-[11px] font-bold text-red-600 gap-1 hover:bg-red-50 rounded-lg"
            >
              {t('清除')}</Button>
          </div>
        </DropdownMenuLabel>
        <ScrollArea className="h-80">
          {failed && !notifications.length ? (
            <Button variant="ghost" onClick={fetchNotifications}>{t('重新加载通知')}</Button>
          ) : notifications.length === 0 ? (
            <EmptyState icon={Bell} title={t('暂无消息通知')} description={t('银河系暂时没有发来新消息。——《银河搭车客指南》')} className="py-6 [&>p:last-child]:italic" />
          ) : (
            <div className="p-1 space-y-0.5">
              {notifications.map(notif => (
                <button
                  key={notif.id}
                  onClick={() => handleItemClick(notif)}
                  className={cn(
                    "w-full text-left p-2.5 rounded-xl cursor-pointer transition-all border border-transparent",
                    notif.is_read ? "opacity-50" : "bg-muted/40 border-border/10 hover:bg-muted/60",
                    "group/item"
                  )}
                >
                  <div className="flex gap-2.5 text-left">
                    <div className="h-5 w-5 rounded-md bg-card border border-border flex items-center justify-center shrink-0 mt-0.5">
                      {getIcon(notif.ntype)}
                    </div>
                    <div className="flex-1 min-w-0">
                      <p className="text-[13px] font-medium text-foreground leading-tight">{notif.title}</p>
                      <p className="text-[12px] font-medium text-muted-foreground leading-relaxed mt-1 break-words whitespace-pre-wrap">{notif.content}</p>
                      <p className="text-xs text-muted-foreground mt-1.5">
                        {new Date(notif.created_at).toLocaleString(getLocale(), {month: '2-digit', day: '2-digit', hour: '2-digit', minute:'2-digit'})}
                      </p>
                    </div>
                  </div>
                </button>
              ))}
            </div>
          )}
        </ScrollArea>
      </DropdownMenuContent>

      <AlertDialog open={showClearAlert} onOpenChange={setShowClearAlert}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('确认清除所有通知？')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('此操作将永久删除通知中心里的消息，不可恢复。')}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t('取消')}</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={async () => {
                const ok = await clearAll();
                if (useAuthStore.getState().user?.id !== userId) return;
                if (!ok) { toast.error(t('通知清除失败，请重试。')); return; }
                const queryKey = [...queryKeys.notifications.unreadCount, userId];
                await client.cancelQueries({ queryKey });
                client.setQueryData(queryKey, { unread_count: 0 });
                setIsOpen(false);
              }}
            >
              {t('确认清除')}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

    </DropdownMenu>
  );
};
