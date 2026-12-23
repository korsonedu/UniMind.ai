import { t, useLocale } from '@/i18n';
import { WorkspaceToolbar } from '@/components/WorkspaceToolbar';
import { useContext, useEffect, useState, type CSSProperties, type MouseEvent, type ReactNode } from 'react';
import { SidebarSimple, X } from '@phosphor-icons/react';
import * as Dialog from '@radix-ui/react-dialog';
import { useDirectoryWidth } from '@/hooks/useDirectoryWidth';
import { DirectoryResizeHandle } from './DirectoryResizeHandle';
import { WorkspaceTrail } from './WorkspaceTrail';
import { createPortal } from 'react-dom';
import { useOutletContext } from 'react-router-dom';
import { SpaceSwitcher } from './SpaceSwitcher';
import { MobileDrawerBrandMark, MobileMenuIcon, type MobileNavigationSlot } from './MobileNavPrimitives';
import { ProjectChatSidebarContext, RightSidebarLayoutContext, WorkspaceActiveContext, WorkspaceFocusContext } from './WorkspaceContext';
import { WorkspaceSidebar, useWorkspaceSidebarHost } from './WorkspaceSidebar';

export interface AgentWorkspace { active: boolean; header: ReactNode; activity: ReactNode; preserveSidebar?: boolean; chatContext?: ReactNode; }

interface Props { mobileProjectId?: number | null; directoryInitiallyCollapsed?: boolean; workspace?: AgentWorkspace; native?: boolean; sidebar?: ReactNode; onExitProject?: () => void; children: ReactNode; composer?: ReactNode; mobileHeaderTitle?: ReactNode; title?: string; label?: string; action?: ReactNode; }

/** Opt-in presentation; the existing Agent runtime and workbench keep their behavior. */
export function NativeAgentShell({ native, mobileProjectId, sidebar, onExitProject, children, composer, mobileHeaderTitle, title = t('新对话'), label = t('小宇'), action, workspace, directoryInitiallyCollapsed }: Props) {
  useLocale();
  const [open, setOpen] = useState(false);
  const [drawerProject, setDrawerProject] = useState(mobileProjectId);
  if (drawerProject !== mobileProjectId) {
    setDrawerProject(mobileProjectId);
    if (mobileProjectId != null) setOpen(false);
  }
  const { mobileNavigation } = useOutletContext<{ mobileNavigation?: MobileNavigationSlot }>() ?? {};
  const desktopSidebar = useWorkspaceSidebarHost();
  const useUnifiedSidebar = Boolean(desktopSidebar?.enabled && sidebar);
  const { active: focusMode, navigationOpen, setNavigationOpen } = useContext(WorkspaceFocusContext);
  const hasNavigationDrawer = !!mobileNavigation || !useUnifiedSidebar;
  const drawerTitle = mobileNavigation ? t('应用导航') : t('历史对话');
  const workspaceActive = useContext(WorkspaceActiveContext);
  const { fullscreen: rightSidebarFullscreen, exitFullscreen } = useContext(RightSidebarLayoutContext);
  const { host: chatHost, visible: chatVisible, open: openChat, close: closeChat, setAvailable } = useContext(ProjectChatSidebarContext);
  const activityOpen = !!workspace?.active;
  useEffect(() => {
    setAvailable(workspaceActive && activityOpen);
    if (workspaceActive && activityOpen && !workspace?.preserveSidebar) openChat();
    return () => setAvailable(false);
  }, [workspaceActive, activityOpen, workspace?.preserveSidebar, setAvailable, openChat]);
  const conversation = <div className="um-agent-conversation" aria-label={t('小宇对话')} onKeyDown={event => { if (activityOpen && event.key === 'Escape' && !event.defaultPrevented) { event.preventDefault(); closeChat(); } }}><WorkspaceActiveContext.Provider value={workspaceActive && (!activityOpen || chatVisible)}>{workspace?.chatContext}{children}{composer}</WorkspaceActiveContext.Provider></div>;
  const directory = useDirectoryWidth(undefined, directoryInitiallyCollapsed);
  const directoryHidden = directory.collapsed || rightSidebarFullscreen;
  const changeDrawer = (value: boolean) => {
    if (focusMode) setNavigationOpen(value);
    else {
      if (value) mobileNavigation?.onOpen();
      setOpen(value);
    }
  };
  const closeAfterSessionNavigation = (event: MouseEvent<HTMLElement>) => {
    if ((event.target as Element).closest('[data-session-select], [data-session-new], [data-session-open]')) changeDrawer(false);
  };
  const closeAfterAppNavigation = (event: MouseEvent<HTMLElement>) => {
    if ((event.target as Element).closest('a')) changeDrawer(false);
  };
  if (!native) return <div className="h-full flex um-motion-surface animate-in fade-in duration-[180ms] ease-out">{sidebar}{children}</div>;
  return <div className="um-native-agent um-agent-workspace" data-directory-hidden={directory.collapsed} data-directory-animated={directory.animated || undefined}>
    {useUnifiedSidebar ? <WorkspaceSidebar>
      <div className="contents" onClick={focusMode ? closeAfterSessionNavigation : undefined}>{sidebar}</div>
    </WorkspaceSidebar> : <div className="um-agent-directory" style={{ display: focusMode ? 'none' : undefined,
      width: directory.width, '--um-directory-content-width': `${directory.contentWidth}px` } as CSSProperties}>
      <div aria-hidden={directory.collapsed || undefined} inert={directory.collapsed} className="um-agent-directory-content um-directory-content">{sidebar}</div>
      <DirectoryResizeHandle width={directory.width} onChange={directory.previewWidth} onCommit={directory.changeWidth} label={t('调整历史对话宽度')} />
    </div>}
    <section className="um-agent-main" aria-label={t('小宇工作区')}>
      <Dialog.Root open={focusMode ? navigationOpen : open} onOpenChange={changeDrawer}>
        {!focusMode && <WorkspaceToolbar className="um-agent-toolbar">
          <div>
            {!useUnifiedSidebar && <button className="um-agent-icon-button um-agent-directory-toggle" onClick={() => {
              if (rightSidebarFullscreen) {
                exitFullscreen();
                if (directory.collapsed) directory.expand();
              } else directory.toggle();
            }} aria-label={directoryHidden ? t('展开历史对话') : t('收起历史对话')} title={directoryHidden ? t('展开历史对话') : t('收起历史对话')} aria-expanded={!directoryHidden}><SidebarSimple size={18} /></button>}
            {hasNavigationDrawer && <Dialog.Trigger asChild><button className={mobileNavigation ? 'um-agent-history-button um-mobile-menu-trigger' : 'um-agent-history-button'} aria-label={mobileNavigation ? drawerTitle : t('打开历史对话')}>{mobileNavigation ? <MobileMenuIcon size={20} /> : <SidebarSimple size={18} />}</button></Dialog.Trigger>}
            {mobileNavigation ? (mobileHeaderTitle ?? <span className="um-mobile-header-title um-agent-mobile-title">{label}</span>) : <WorkspaceTrail title={title} crumbs={[{ label, onClick: onExitProject }]} />}
          </div>
          {action && <div className="um-agent-toolbar-actions">{action}</div>}
        </WorkspaceToolbar>}
        {hasNavigationDrawer && <Dialog.Portal>
          {/* Dismissing a touch menu exposes the row underneath before the synthetic click. */}
          <Dialog.Overlay className="um-agent-drawer-overlay" data-mobile-menu={!!mobileNavigation}
            onTouchEnd={mobileNavigation ? event => event.preventDefault() : undefined} />
          <Dialog.Content className="um-native-agent um-agent-drawer" data-mobile-menu={!!mobileNavigation}
            onCloseAutoFocus={event => {
              const trigger = focusMode && document.getElementById('um-focus-navigation-toggle');
              if (!trigger) return;
              event.preventDefault();
              trigger.focus({ preventScroll: true });
            }}>
            <Dialog.Title className="sr-only">{drawerTitle}</Dialog.Title>
            <Dialog.Description className="sr-only">{mobileNavigation ? t('轻点进入对话或项目，长按打开菜单。') : t('搜索、切换或删除历史对话。')}</Dialog.Description>
            {mobileNavigation ? <div className="um-m-drawer-head" onClick={closeAfterAppNavigation}>
              <SpaceSwitcher leading={<MobileDrawerBrandMark />} />
              {mobileNavigation.links}
              <Dialog.Close asChild><button type="button" className="um-m-drawer-close" aria-label={t('关闭')} data-native-back-close={focusMode || undefined}><X size={18} /></button></Dialog.Close>
            </div> : <Dialog.Close asChild><button className="um-agent-drawer-close" aria-label={t('关闭历史对话')}><X size={18} /></button></Dialog.Close>}
            <div className={mobileNavigation ? 'um-agent-drawer-history um-m-drawer-body' : 'um-agent-drawer-history'} onClick={closeAfterSessionNavigation}>{sidebar}</div>
            {mobileNavigation?.account && <div className="um-m-drawer-footer" onClick={closeAfterAppNavigation}>{mobileNavigation.account}</div>}
          </Dialog.Content>
        </Dialog.Portal>}
      </Dialog.Root>
      {workspace?.header}
      <div className="um-agent-work-panels">
        <section className="um-agent-activity" aria-label={t('当前学习活动')} hidden={!activityOpen}><WorkspaceActiveContext.Provider value={workspaceActive && activityOpen}>{workspace?.activity}</WorkspaceActiveContext.Provider></section>
        {activityOpen && chatHost ? createPortal(conversation, chatHost) : conversation}
      </div>
    </section>
  </div>;
}
