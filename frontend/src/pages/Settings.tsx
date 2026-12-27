import { SearchClear } from '@/components/ui/search-clear';
import { clearSearchOnEscape } from '@/components/ui/search-clear-keyboard';
import { InstitutionServices } from '@/components/settings/InstitutionServices';
import { LearningMemoryConnections } from '@/components/LearningMemoryConnections';
import { LanguageSelect } from '@/components/LanguageSelect';
import { t, useLocale } from '@/i18n';
import { SelectField, SelectOption } from '@/components/ui/select';
import { supportsNoteFiles } from '@/lib/noteFiles';
import { NoteStorageSettings } from '@/components/settings/NoteStorageSettings';
import { DesktopSettings } from '@/components/DesktopSettings';
import { AndroidUpdateSettings } from '@/components/AndroidUpdateSettings';
import { Capacitor } from '@capacitor/core';
import { ThemeSceneSwitch } from '@/components/settings/ThemeSceneSwitch';
import { APP_VERSION, APP_BUILD } from '@/constants/version';
import NoteAISettings from './notes/NoteAISettings';
import { formatApiErrorToast } from '@/lib/apiError';
import { activeWorkspace } from '@/lib/activeWorkspace';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { MorphButton, type MorphButtonStatus } from '@/components/ui/morph-button';
import { Switch } from '@/components/ui/switch';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { Portal as TooltipPortal } from '@radix-ui/react-tooltip';
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar';
import { useAuthStore, flushNativeToken } from '@/store/useAuthStore';
import { FEATURES, useInstitutionStore } from '@/store/useInstitutionStore';
import { useSystemStore, DEFAULT_EXPERIENCE, type ExperiencePreferences } from '@/store/useSystemStore';
import { ArrowCounterClockwise, FloppyDisk, CreditCard, ArrowRight, MagnifyingGlass, UserCircle, Palette, Notebook, Database, DownloadSimple, SlidersHorizontal, Bell, Keyboard, HardDrives, ArrowLeft, ChatCircle, GraduationCap, Buildings, PlugsConnected, WarningCircle, CaretRight, SignOut, Info } from '@phosphor-icons/react';
import { AlertDialog, AlertDialogContent, AlertDialogHeader, AlertDialogTitle, AlertDialogDescription, AlertDialogFooter, AlertDialogCancel } from '@/components/ui/alert-dialog';
import { saveBeforeLogout } from '@/lib/offlineData';
import api, { logoutSession } from '@/lib/api';
import { getServerOrigin, isNativePlatform, SERVER_ORIGIN_CHANGED_EVENT } from '@/lib/serverConfig';
import { ServerConfigControl } from '@/components/ServerConfigControl';
import { WorkspaceSidebar, useWorkspaceSidebarHost } from '@/components/WorkspaceSidebar';
import { useIsMobile } from '@/lib/useIsMobile';
import { queryClient } from '@/lib/queryClient';
import { queryKeys } from '@/lib/queryKeys';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import '@/styles/settings.css';

const SECTIONS = [
  { id: 'general', label: '常规', icon: SlidersHorizontal, keywords: '发送 Enter 快捷键 启动 开机' },
  { id: 'notifications', label: '通知', icon: Bell, keywords: '通知 提醒 回复', desktopOnly: true },
  { id: 'appearance', label: '外观', icon: Palette, keywords: '主题 浅色 深色 系统 界面 字号 密度 动效 语言' },
  { id: 'learning', label: '学习与播放', icon: GraduationCap, keywords: '练习 题量 新题 复习 课程 倍速 字幕' },
  { id: 'notes', label: '个性化', icon: Notebook, keywords: 'AI 阅读 笔记 了解 小宇 个性化' },
  { id: 'institution', label: '机构与学习服务', icon: Buildings, keywords: '机构 学习 服务 workspace 邀请码 加入 课程 管理 学生' },
  { id: 'account', label: '账户', icon: UserCircle, keywords: '昵称 简介 头像 风格 账号 邮箱 密码 修改 服务 使用情况' },
  { id: 'shortcuts', label: '键盘快捷键', icon: Keyboard, keywords: '键盘 快捷键 Enter 发送 全局', desktopOnly: true },
  { id: 'storage', label: '存储', icon: HardDrives, keywords: '下载 离线 缓存 同步 存储 位置 笔记 目录 文件夹' },
  { id: 'data', label: '数据管理', icon: Database, keywords: '导出 下载 注销 删除 隐私 协议 离线 缓存 同步' },
  { id: 'about', label: '关于 UniMind.ai', icon: ChatCircle, keywords: '客户端 版本 关于 更新', desktopOnly: true },
  { id: 'agent-connections', label: '连接', icon: PlugsConnected, keywords: '高级 连接 外部 Agent 授权 学习记忆 MCP Codex WorkBuddy Notion Obsidian GitHub' },
] as const;
const AVATAR_STYLES: Record<string, string> = {
  avataaars: '简约角色', bottts: '机器人', 'pixel-art': '像素艺术', adventurer: '冒险家',
  'big-smile': '大笑脸', micah: '扁平化', lorelei: '手绘风格', notionists: '极简主义',
};

export const Settings: React.FC = () => {
  const locale = useLocale();
  const isMobile = useIsMobile();
  const navigate = useNavigate();
  const desktopSidebar = useWorkspaceSidebarHost();
  const useUnifiedSidebar = Boolean(desktopSidebar?.enabled);
  const { theme, setTheme, setPageHeader, readingSize, density, reduceMotion, sendShortcut, practiceCount, practicePreference, videoSpeed, videoSubtitles, setExperience } = useSystemStore();
  const user = useAuthStore(state => state.user);
  const logout = useAuthStore(state => state.logout);
  const canConnectAgents = useInstitutionStore(state => state.features.includes('learning.memory.connectors'));
  const hasCoursePractice = useInstitutionStore(state => state.hasFeature(FEATURES.QUIZ_EXAM));
  const showPracticeSettings = activeWorkspace() !== 'personal' && hasCoursePractice;
  const updateUser = useAuthStore(state => state.updateUser);
  const setAuth = useAuthStore(state => state.setAuth);
  const nativePlatform = isNativePlatform();
  const [serverOrigin, setServerOriginState] = useState(getServerOrigin);
  const [params, setParams] = useSearchParams();
  const rawSection = params.get('section');
  const mobileIndexMode = isMobile && !rawSection;
  const mobileDetailMode = isMobile && Boolean(rawSection);
  const requestedSection = rawSection || 'general';
  const section = ['profile', 'security'].includes(requestedSection) ? 'account' : ['chat', 'desktop'].includes(requestedSection) ? 'general'
    : requestedSection === 'advanced' ? 'agent-connections' : requestedSection;
  const setSection = (value: string) => setParams(previous => { const next = new URLSearchParams(previous); next.set('section', value); return next; }, { replace: !mobileIndexMode });
  const [editing, setEditing] = useState<'profile' | 'email' | 'password' | null>(null);
  const [accountError, setAccountError] = useState(false);
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [emailSave, setEmailSave] = useState<MorphButtonStatus>('idle');
  const [exportFailed, setExportFailed] = useState(false);
  const [profileSave, setProfileSave] = useState<'idle' | 'success' | 'error'>('idle');
  const [profile, setProfile] = useState({ nickname: user?.nickname || user?.username || '', bio: user?.bio || '' });
  const [avatar, setAvatar] = useState({ style: user?.avatar_style || 'avataaars', seed: user?.avatar_seed || '' });
  const avatarInput = useRef<HTMLInputElement>(null);
  const [photo, setPhoto] = useState<{ file: File; url: string } | null>(null);
  const [removePhoto, setRemovePhoto] = useState(false);
  useEffect(() => () => { if (photo) URL.revokeObjectURL(photo.url); }, [photo]);
  const [email, setEmail] = useState('');
  const [passwords, setPasswords] = useState({ old: '', new: '' });
  const [deleteOpen, setDeleteOpen] = useState(false);
  const noPassword = user?.has_password === false;
  const [code, setCode] = useState('');
  const [sentTo, setSentTo] = useState('');
  const unchangedEmail = user?.email_verified !== false && email.trim().toLowerCase() === user?.email?.toLowerCase();
  const [deletePassword, setDeletePassword] = useState('');
  const contentRef = useRef<HTMLElement>(null);
  const [nav, setNav] = useState<HTMLDivElement | null>(null);
  const navHighlightRef = useRef<HTMLDivElement>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const deleteTriggerRef = useRef<HTMLButtonElement>(null);
  const noteStorage = !!user?.id && supportsNoteFiles();
  const filtered = SECTIONS.filter(item => item.id !== 'agent-connections' || canConnectAgents)
    .filter(item => item.id !== 'storage' || noteStorage || !!window.unimindDesktop)
    .filter(item => !('desktopOnly' in item) || !!window.unimindDesktop)
    .filter(item => {
      const keywords = item.id === 'learning' && !showPracticeSettings ? '课程 倍速 字幕' : item.keywords;
      const floating = window.unimindDesktop && (item.id === 'general' || item.id === 'shortcuts')
        ? '全局小宇浮窗 截屏 剪贴板 划词 选中文本' : '';
      return `${t(item.label)} ${t(keywords)} ${keywords} ${t(floating)} ${floating}`.toLowerCase().includes(query.trim().toLowerCase());
    });
  const current = filtered.find(item => item.id === section) || filtered[0];
  const photoUrl = photo?.url || (!removePhoto && user?.avatar_url?.startsWith('data:image/') ? user.avatar_url : '');
  const previewUrl = photoUrl || `/api/users/avatar/${avatar.style}/${encodeURIComponent(avatar.seed.trim() || 'user-' + user?.id)}/`;

  useLayoutEffect(() => {
    const highlight = navHighlightRef.current;
    if (!nav || !highlight) return;
    const selected = nav.querySelector<HTMLElement>('button[aria-current="page"]');
    highlight.hidden = !selected;
    if (!selected) return;
    const positionHighlight = () => {
      const bounds = nav.getBoundingClientRect();
      const item = selected.getBoundingClientRect();
      highlight.style.width = `${item.width}px`;
      highlight.style.height = `${item.height}px`;
      highlight.style.translate = `${item.left - bounds.left + nav.scrollLeft}px ${item.top - bounds.top + nav.scrollTop}px`;
    };
    positionHighlight();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(positionHighlight);
    observer.observe(nav);
    observer.observe(selected);
    return () => observer.disconnect();
  }, [nav, current?.id, query]);

  useEffect(() => {
    setPageHeader(mobileDetailMode && current ? t(current.label) : t("设置"));
    return () => setPageHeader('');
  }, [setPageHeader, locale, mobileDetailMode, current]);
  useEffect(() => { contentRef.current?.scrollTo({ top: 0 }); }, [current?.id, mobileIndexMode]);
  useEffect(() => {
    if (!nativePlatform) return;
    const sync = () => setServerOriginState(getServerOrigin());
    window.addEventListener(SERVER_ORIGIN_CHANGED_EVENT, sync);
    return () => window.removeEventListener(SERVER_ORIGIN_CHANGED_EVENT, sync);
  }, [nativePlatform]);

  useEffect(() => {
    if (current?.id !== 'account') return;
    let cancelled = false;
    void api.get('/users/me/').then(({ data }) => { if (!cancelled) { updateUser(data); setAccountError(false); } }).catch(() => { if (!cancelled) setAccountError(true); });
    return () => { cancelled = true; };
  }, [current?.id, updateUser]);

  const startEditing = (value: 'profile' | 'email' | 'password') => {
    setProfileSave('idle');
    setEmailSave('idle');
    setProfile({ nickname: user?.nickname || user?.username || '', bio: user?.bio || '' });
    setPhoto(null); setRemovePhoto(false);
    setAvatar({ style: user?.avatar_style || 'avataaars', seed: user?.avatar_seed || '' });
    setCode(''); setSentTo('');
    setEmail(user?.email || ''); setPasswords({ old: '', new: '' }); setEditing(value);
  };
  const handleSaveProfile = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy('profile');
    setProfileSave('idle');
    try {
      const fields = { ...profile, avatar_style: avatar.style, avatar_seed: avatar.seed };
      const form = new FormData();
      if (photo) {
        for (const [key, value] of Object.entries(fields)) form.append(key, value);
        form.append('avatar_file', photo.file);
      }
      const { data } = await api.patch('/users/me/update/', photo ? form : { ...fields, remove_avatar: removePhoto });
      setPhoto(null);
      if (useAuthStore.getState().user?.id !== data.id) return;
      updateUser(data);
      queryClient.setQueryData(queryKeys.user.me, (old: typeof data) => old?.id === data.id ? { ...old, ...data } : old);
      setProfileSave('success');
      await new Promise(resolve => window.setTimeout(resolve, 700));
      setEditing(null);
    } catch (error) {
      setProfileSave('error');
      toast.error(formatApiErrorToast(error, t("个人资料保存失败，请重试。")));
    } finally {
      setBusy(null);
    }
  };
  const verification = (purpose: 'change_email' | 'first_password' | 'delete_account') => {
    const address = purpose === 'change_email' ? email.trim() : user?.email;
    const send = async () => {
      setBusy('code');
      try {
        await api.post('/users/send-verification-code/', { purpose, email: address });
        setSentTo(purpose + address);
      } catch (error) { toast.error(formatApiErrorToast(error, t('验证码发送失败'))); }
      finally { setBusy(null); }
    };
    return <div className="mt-3 flex items-center gap-2">
      <Input aria-label={t('邮箱验证码')} required autoComplete="one-time-code" inputMode="numeric" placeholder={t('邮箱验证码')}
        value={code} onChange={e => setCode(e.target.value.trim())} />
      <Button type="button" variant="outline" disabled={!!busy || (purpose === 'change_email' && (!address || unchangedEmail))}
        onClick={() => void send()}>{t(sentTo === purpose + address ? '重新发送' : '发送验证码')}</Button>
    </div>;
  };
  const handleUpdateEmail = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy || !email.trim()) return;
    setBusy('email');
    setEmailSave('idle');
    const value = email.trim();
    try {
      const { data } = await api.patch('/users/me/email/', { email: value, code });
      updateUser({ email: data.email, email_verified: true });
      void queryClient.invalidateQueries({ queryKey: queryKeys.user.me });
      setEmailSave('success');
      await new Promise(resolve => window.setTimeout(resolve, 700));
      setEditing(null);
      setEmail('');
    } catch (error) {
      setEmailSave('error');
      toast.error(formatApiErrorToast(error, t("邮箱更新失败，请重试。")));
    }
    finally { setBusy(null); }
  };
  const handleUpdatePassword = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy('password');
    try {
      const { data } = await api.patch('/users/me/password/', {
        ...(noPassword ? { code } : { old_password: passwords.old }), new_password: passwords.new, ...(nativePlatform && { remember_device: true }),
      });
      if (nativePlatform && typeof data?.token === 'string' && data.token && user) {
        setAuth(user, data.token, data.refresh_token);
        await flushNativeToken();
        void queryClient.invalidateQueries({ queryKey: ['native-media'] });
      }
      updateUser({ has_password: true });
      setEditing(null); setPasswords({ old: '', new: '' });
    } catch (error) { toast.error(formatApiErrorToast(error, t("密码更新失败，请核对后重试。"))); }
    finally { setBusy(null); }
  };
  const exportData = async () => {
    if (busy) return;
    setBusy('export');
    setExportFailed(false);
    try {
      const { data } = await api.get('/users/me/data-export/', { responseType: 'blob' });
      const url = URL.createObjectURL(data);
      const link = document.createElement('a'); link.href = url; link.download = 'unimind_data_export.json'; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 0);
      toast.success(t("数据已导出"));
    } catch (error) {
      setExportFailed(true);
      toast.error(formatApiErrorToast(error, t("导出失败，请重试。")));
    }
    finally { setBusy(null); }
  };
  const deleteAccount = async (event: React.FormEvent) => {
    event.preventDefault();
    if (busy || !(noPassword ? code : deletePassword)) return;
    setBusy('delete');
    try {
      await api.post('/users/me/delete/', noPassword ? { verification_code: code } : { password: deletePassword });
      await queryClient.cancelQueries(); queryClient.clear(); useAuthStore.getState().logout();
      window.location.href = '/';
    } catch (error) { toast.error(formatApiErrorToast(error, t("注销失败，请核对密码后重试。"))); }
    finally { setBusy(null); }
  };

  const handleLogout = async () => {
    try { await saveBeforeLogout(); } catch { toast.error(t('笔记尚未保存，请保留内容后再退出。')); return; }
    try { await logoutSession(); } catch { /* Local logout remains available. */ }
    await queryClient.cancelQueries();
    queryClient.clear();
    logout();
    navigate('/login', { replace: true });
  };
  const closeEditor = () => {
    setPhoto(null);
    setEditing(null);
    setPasswords({ old: '', new: '' });
    setEmail('');
  };
  const themeLabel = theme === 'dark' ? t('深色') : theme === 'light' ? t('浅色') : t('跟随系统');
  const roleLabel = user?.is_admin || user?.role === 'admin' ? t('管理员') : user?.is_member ? t('课程学员') : t('注册学生');

  const avatarUrl = user?.avatar_url;
  const displayName = user?.nickname || user?.username || '';
  const profileSubtitle = user?.email ? `${user.email} · ${roleLabel}` : roleLabel;

  const mobileSettingsIndex = (
    <div className="um-m-settings-index">
      <button type="button" className="um-m-settings-profile-card" onClick={() => setSection('account')}>
        <Avatar className="h-11 w-11 shrink-0">
          <AvatarImage src={avatarUrl} alt={displayName} />
          <AvatarFallback className="bg-[var(--m-accent-soft)] text-[var(--m-accent)] font-semibold text-sm">
            {(displayName || '?')[0]}
          </AvatarFallback>
        </Avatar>
        <div className="um-m-settings-profile-info">
          <strong>{displayName}</strong>
          <span>{profileSubtitle}</span>
        </div>
        <CaretRight size={16} className="um-m-settings-item-chevron" aria-hidden="true" />
      </button>

      <section className="um-m-settings-card" aria-label={t('服务与空间')}>
        <Link to="/billing" className="um-m-settings-item">
          <CreditCard size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
          <span className="um-m-settings-item-label">{t('我的服务')}</span>
          <span className="um-m-settings-item-meta">{roleLabel}</span>
          <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
        </Link>
        <button type="button" className="um-m-settings-item" onClick={() => setSection('institution')}>
          <Buildings size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
          <span className="um-m-settings-item-label">{t('机构与学习服务')}</span>
          <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
        </button>
      </section>

      <div className="um-m-settings-section">
        <p className="um-m-settings-section-label">{t('偏好设置')}</p>
        <section className="um-m-settings-card" aria-label={t('偏好设置')}>
          <button type="button" className="um-m-settings-item" onClick={() => setSection('appearance')}>
            <Palette size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
            <span className="um-m-settings-item-label">{t('外观与语言')}</span>
            <span className="um-m-settings-item-meta">{themeLabel}</span>
            <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
          </button>
          <button type="button" className="um-m-settings-item" onClick={() => setSection('general')}>
            <SlidersHorizontal size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
            <span className="um-m-settings-item-label">{t('常规')}</span>
            <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
          </button>
          <button type="button" className="um-m-settings-item" onClick={() => setSection('learning')}>
            <GraduationCap size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
            <span className="um-m-settings-item-label">{t('学习与播放')}</span>
            <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
          </button>
          <button type="button" className="um-m-settings-item" onClick={() => setSection('notes')}>
            <Notebook size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
            <span className="um-m-settings-item-label">{t('个性化')}</span>
            <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
          </button>
        </section>
      </div>

      <div className="um-m-settings-section">
        <p className="um-m-settings-section-label">{t('数据与关于')}</p>
        <section className="um-m-settings-card" aria-label={t('数据与关于')}>
          {canConnectAgents && (
            <button type="button" className="um-m-settings-item" onClick={() => setSection('agent-connections')}>
              <PlugsConnected size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
              <span className="um-m-settings-item-label">{t('连接')}</span>
              <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
            </button>
          )}
          {(noteStorage || window.unimindDesktop) && <button type="button" className="um-m-settings-item" onClick={() => setSection('storage')}>
            <HardDrives size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
            <span className="um-m-settings-item-label">{t('存储')}</span>
            <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
          </button>}
          <button type="button" className="um-m-settings-item" onClick={() => setSection('data')}>
            <Database size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
            <span className="um-m-settings-item-label">{t('数据管理')}</span>
            <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
          </button>
          {Capacitor.getPlatform() === 'android' ? (
            <button type="button" className="um-m-settings-item" onClick={() => setSection('general')}>
              <Info size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
              <span className="um-m-settings-item-label">{t('检查更新')}</span>
              <span className="um-m-settings-item-meta font-mono">v{APP_VERSION}</span>
              <CaretRight size={15} className="um-m-settings-item-chevron" aria-hidden="true" />
            </button>
          ) : (
            <div className="um-m-settings-item um-m-settings-item-static">
              <Info size={19} weight="regular" className="um-m-settings-item-icon" aria-hidden="true" />
              <span className="um-m-settings-item-label">{t('当前版本')}</span>
              <span className="um-m-settings-item-meta font-mono">v{APP_VERSION}</span>
            </div>
          )}
        </section>
      </div>

      <section className="um-m-settings-card um-m-settings-logout-card">
        <button type="button" className="um-m-settings-item um-m-settings-logout-button" onClick={() => void handleLogout()}>
          <SignOut size={19} weight="regular" aria-hidden="true" />
          <span className="um-m-settings-item-label">{t('退出登录')}</span>
        </button>
      </section>

      <footer className="um-m-settings-legal-footer">
        <Link to="/privacy">{t('隐私政策')}</Link>
        <span aria-hidden="true">·</span>
        <Link to="/terms">{t('用户协议')}</Link>
      </footer>
    </div>
  );

  const settingsNav = (
    <aside className="um-settings-sidebar" aria-label={t("设置目录")}>
      <Link to="/xiaoyu" className="um-settings-back"><ArrowLeft size={16} aria-hidden="true" />{t("返回小宇")}</Link>
      <h1>{t("设置")}</h1>
      <div className="um-settings-search"><MagnifyingGlass size={17} aria-hidden="true" /><input ref={searchInput} aria-label={t("搜索设置")} placeholder={t("搜索设置")} value={query}
        onChange={event => setQuery(event.target.value)} onKeyDown={event => { clearSearchOnEscape(event, query, () => setQuery('')); }} />
        <SearchClear value={query} onClear={() => setQuery('')} input={searchInput} /></div>
      <div ref={setNav} className="um-settings-nav-groups">
      <div ref={navHighlightRef} className="um-settings-nav-highlight" aria-hidden="true" />
      {(['个人', '高级'] as const).map(category => {
        const items = filtered.filter(item => (item.id === 'agent-connections') === (category === '高级'));
        return items.length > 0 && <div key={category}>
          <p className="um-settings-nav-label">{t(category)}</p>
          <nav aria-label={t(category)}>{items.map(item => <button key={item.id} type="button" aria-current={current?.id === item.id ? 'page' : undefined} aria-controls="settings-content" onClick={() => setSection(item.id)}><item.icon size={18} aria-hidden="true" />{t(item.label)}</button>)}</nav>
        </div>;
      })}
      </div>
    </aside>
  );

  return <div className="um-settings-workspace" data-product-version={APP_VERSION} data-product-build={APP_BUILD} data-unified-sidebar={useUnifiedSidebar || undefined} data-mobile-view={mobileIndexMode ? 'index' : mobileDetailMode ? 'detail' : undefined}>
    {!isMobile && (useUnifiedSidebar ? <WorkspaceSidebar>{settingsNav}</WorkspaceSidebar> : settingsNav)}
    <main ref={contentRef} className="um-settings-content" id="settings-content" aria-labelledby={mobileIndexMode ? undefined : "settings-section-title"}>
      {mobileIndexMode ? mobileSettingsIndex : <div className="um-settings-reading">
        <header className="um-settings-heading flex items-center gap-2">
          <h2 id="settings-section-title">{t(current?.label || t("搜索设置"))}</h2>
          {current?.id === 'agent-connections' &&
            <Tooltip>
              <TooltipTrigger asChild>
                <button type="button" aria-label={t('查看 MCP 接入步骤')}
                  className="inline-flex size-6 items-center justify-center rounded-full text-muted-foreground hover:text-foreground focus-visible:outline focus-visible:outline-2">
                  <WarningCircle size={15} aria-hidden="true" />
                </button>
              </TooltipTrigger>
              <TooltipPortal>
                <TooltipContent side="bottom" align="start" className="max-w-72 py-2.5 leading-relaxed">
                  <ol className="list-decimal space-y-1 pl-4">
                    <li>{t('从本页「MCP 地址」一栏复制地址。')}</li>
                    <li>{t('填写连接名称并创建凭证，复制仅显示一次的 Bearer 凭证。')}</li>
                    <li>{t('在目标 Agent 的 MCP 设置中新建 Streamable HTTP 连接，填入地址和 Bearer 凭证。')}</li>
                  </ol>
                  <p className="mt-2">{t('默认可读取当前学习空间的路径、听课进度、小宇问答和任务结果。笔记单独开启。')}</p>
                </TooltipContent>
              </TooltipPortal>
            </Tooltip>}
        </header>
        {!current && <div className="um-settings-empty"><button type="button" onClick={() => setQuery('')}>{t("清除搜索")}</button></div>}
        {current?.id === 'institution' && <InstitutionServices />}
        {current?.id === 'agent-connections' && <LearningMemoryConnections />}
        {current?.id === 'notifications' && <DesktopSettings key="notifications" section="notifications" />}
        {current?.id === 'storage' && <>
          {noteStorage && <NoteStorageSettings key={user.id} userId={user.id} />}
          {window.unimindDesktop && <DesktopSettings key="storage" section="storage" />}
        </>}
        {current?.id === 'shortcuts' && <>
          <DesktopSettings key="shortcuts" section="shortcuts" />
        </>}
        {current?.id === 'account' && <>
          {accountError && <p className="um-desktop-error" role="alert">{t("账户资料刷新失败，请刷新页面重试。")}</p>}
          <h3 className="um-settings-group-title">{t("个人资料")}</h3>
          <section className="um-settings-group" aria-label={t("当前个人资料")}>
            <div className="um-settings-row um-settings-profile-summary"><Avatar className="h-14 w-14"><AvatarImage src={user?.avatar_url} alt={t("当前头像")} /><AvatarFallback>{(user?.nickname || user?.username || '?')[0]}</AvatarFallback></Avatar><div><strong>{user?.nickname || user?.username}</strong></div><Button type="button" variant="outline" onClick={() => startEditing('profile')}>{t("修改资料")}</Button></div>
            <div className="um-settings-row"><span>{t("昵称")}</span><span className="um-settings-value">{user?.nickname || t("未设置")}</span></div>
            <div className="um-settings-row"><span>{t("登录账号")}</span><span className="um-settings-value">{user?.username}</span></div>
            <div className="um-settings-row"><span>{t("个人简介")}</span><span className="um-settings-value">{user?.bio || t("未填写")}</span></div>
          </section>
          <h3 className="um-settings-group-title">{t("账户安全")}</h3>
          <section className="um-settings-group" aria-label={t("账户安全")}>
            <div className="um-settings-row"><span>{t("电子邮箱")}</span><div className="um-settings-account-value"><span className="um-settings-value">{user?.email || (accountError ? t("读取失败") : user?.email === '' ? t("未绑定") : t("正在读取…"))}</span><Button type="button" variant="outline" onClick={() => startEditing('email')}>{t("修改邮箱")}</Button></div></div>
            <div className="um-settings-row"><span>{t("登录密码")}</span><div className="um-settings-account-value"><span className="um-settings-value">{noPassword ? t('未设置') : '••••••••'}</span><Button type="button" variant="outline" onClick={() => startEditing('password')}>{t(noPassword ? '设置密码' : '修改密码')}</Button></div></div>
          </section>
          <h3 className="um-settings-group-title">{t("身份与服务")}</h3>
          <section className="um-settings-group" aria-label={t("身份与服务")}>
            <div className="um-settings-row"><span>{t("当前身份")}</span><span className="um-settings-value">{user?.is_admin || user?.role === 'admin' ? t("管理员") : user?.is_member ? t("课程学员") : t("注册学生")}</span></div>
            <div className="um-settings-row"><div><span>{t("使用情况与计费")}</span></div><Button asChild variant="outline"><Link to="/billing"><CreditCard size={16} />{t("查看服务")}<ArrowRight size={15} /></Link></Button></div>
          </section>
          <h3 className="um-settings-group-title">{t("账户注销")}</h3><section className="um-settings-group"><div className="um-settings-row"><div><span>{t("注销账户")}</span></div><Button type="button" variant="outline" className="um-settings-danger" ref={deleteTriggerRef} disabled={!!busy} onClick={() => { setCode(''); setSentTo(''); setDeleteOpen(true); }}>{t("注销账户")}</Button></div></section>
        </>}
        {current?.id === 'appearance' && <>
          <section className="um-settings-group"><div className="um-settings-row"><div><label htmlFor="settings-language">{t('语言')}</label></div><LanguageSelect variant="field" id="settings-language" /></div></section>
          <section className="um-settings-appearance" aria-labelledby="settings-appearance">
            <div><h3 id="settings-appearance">{t("界面外观")}</h3></div>
            <ThemeSceneSwitch value={theme} onChange={setTheme} reduceMotion={reduceMotion} />
          </section>
          <h3 className="um-settings-group-title">{t("阅读与显示")}</h3>
          <section className="um-settings-group">
            <div className="um-settings-row"><div><label htmlFor="settings-reading-size">{t("阅读字号")}</label></div><SelectField id="settings-reading-size" value={readingSize} onValueChange={value => setExperience({ readingSize: value as ExperiencePreferences['readingSize'] })}><SelectOption value="standard">{t("标准")}</SelectOption><SelectOption value="large">{t("较大")}</SelectOption><SelectOption value="larger">{t("更大")}</SelectOption></SelectField></div>
            {!isMobile && <div className="um-settings-row"><div><label htmlFor="settings-density">{t("列表密度")}</label></div><SelectField id="settings-density" value={density} onValueChange={value => setExperience({ density: value as ExperiencePreferences['density'] })}><SelectOption value="standard">{t("标准")}</SelectOption><SelectOption value="compact">{t("紧凑")}</SelectOption></SelectField></div>}
            <div className="um-settings-row"><div><label htmlFor="settings-reduce-motion">{t("减少界面动效")}</label></div><Switch id="settings-reduce-motion" checked={reduceMotion} onCheckedChange={value => setExperience({ reduceMotion: value })} /></div>
          </section>
          <footer className="um-settings-footer"><Button type="button" variant="outline" onClick={() => { setTheme('system'); setExperience({ readingSize: DEFAULT_EXPERIENCE.readingSize, density: DEFAULT_EXPERIENCE.density, reduceMotion: DEFAULT_EXPERIENCE.reduceMotion }); toast.success(t("已恢复外观默认设置")); }}><ArrowCounterClockwise size={16} />{t("恢复外观默认")}</Button></footer>
        </>}
        {current?.id === 'general' && <>
          {Capacitor.getPlatform() === 'android' && <AndroidUpdateSettings />}
          {nativePlatform && <>
            <h3 className="um-settings-group-title">{t('服务器连接')}</h3>
            <section className="um-settings-group" aria-label={t('服务器连接')}>
              <div className="um-settings-row"><span>{t('当前服务器')}</span><span className="um-settings-value font-mono">{serverOrigin}</span></div>
              <div className="um-settings-row um-settings-server"><p>{t('仅此设备生效。修改服务器地址会清空当前登录态和本地请求缓存。')}</p><ServerConfigControl variant="outline" label={t('更改服务器地址')} onOriginChanged={setServerOriginState} /></div>
            </section>
          </>}
          {!isMobile && <>
            <h3 className="um-settings-group-title">{t("对话")}</h3>
            <section className="um-settings-group">
              <div className="um-settings-row"><div><label htmlFor="settings-send-shortcut">{t("发送消息")}</label></div><SelectField id="settings-send-shortcut" value={sendShortcut} onValueChange={value => setExperience({ sendShortcut: value as ExperiencePreferences['sendShortcut'] })}><SelectOption value="enter">{t("Enter 发送")}</SelectOption><SelectOption value="modifier-enter">{t("⌘ / Ctrl+Enter 发送")}</SelectOption></SelectField></div>
            </section>
            <footer className="um-settings-footer"><Button type="button" variant="outline" onClick={() => { setExperience({ sendShortcut: DEFAULT_EXPERIENCE.sendShortcut }); toast.success(t("已恢复对话默认设置")); }}><ArrowCounterClockwise size={16} />{t("恢复对话默认")}</Button></footer>
          </>}
          <DesktopSettings key="general" section="general" />
        </>}
        {current?.id === 'learning' && <>
          {showPracticeSettings && <>
            <h3 className="um-settings-group-title">{t("练习")}</h3>
            <section className="um-settings-group">
              <div className="um-settings-row"><div><label htmlFor="settings-practice-count">{t("默认题量")}</label></div><SelectField id="settings-practice-count" value={practiceCount} onValueChange={value => setExperience({ practiceCount: value as ExperiencePreferences['practiceCount'] })}><SelectOption value="recommended">{t("按学习情况推荐")}</SelectOption><SelectOption value="5">{t("5 题")}</SelectOption><SelectOption value="10">{t("10 题")}</SelectOption><SelectOption value="20">{t("20 题")}</SelectOption></SelectField></div>
              <div className="um-settings-row"><div><label htmlFor="settings-practice-preference">{t("选题偏好")}</label></div><SelectField id="settings-practice-preference" value={practicePreference} onValueChange={value => setExperience({ practicePreference: value as ExperiencePreferences['practicePreference'] })}><SelectOption value="balanced">{t("均衡")}</SelectOption><SelectOption value="new_first">{t("偏新题")}</SelectOption><SelectOption value="review_first">{t("偏复习")}</SelectOption></SelectField></div>
            </section>
          </>}
          <h3 className="um-settings-group-title">{t("在线课程播放")}</h3>
          <section className="um-settings-group">
            <div className="um-settings-row"><div><label htmlFor="settings-video-speed">{t("默认倍速")}</label></div><SelectField id="settings-video-speed" value={videoSpeed} onValueChange={value => setExperience({ videoSpeed: Number(value) as ExperiencePreferences['videoSpeed'] })}><SelectOption value="1">1x</SelectOption><SelectOption value="1.25">1.25x</SelectOption><SelectOption value="1.5">1.5x</SelectOption><SelectOption value="2">2x</SelectOption></SelectField></div>
            <div className="um-settings-row"><div><label htmlFor="settings-video-subtitles">{t("默认显示字幕")}</label></div><Switch id="settings-video-subtitles" checked={videoSubtitles} onCheckedChange={value => setExperience({ videoSubtitles: value })} /></div>
          </section>
          <footer className="um-settings-footer"><Button type="button" variant="outline" onClick={() => { setExperience({ ...(showPracticeSettings && { practiceCount: DEFAULT_EXPERIENCE.practiceCount, practicePreference: DEFAULT_EXPERIENCE.practicePreference }), videoSpeed: DEFAULT_EXPERIENCE.videoSpeed, videoSubtitles: DEFAULT_EXPERIENCE.videoSubtitles }); toast.success(t("已恢复学习默认设置")); }}><ArrowCounterClockwise size={16} />{t("恢复学习默认")}</Button></footer>
        </>}
        {current?.id === 'notes' && <>
          <h3 className="um-settings-group-title">{t("笔记参考")}</h3>
          <section className="um-settings-group"><div className="um-settings-note-ai"><NoteAISettings /></div></section>
        </>}
        {current?.id === 'about' && <DesktopSettings key="updates" section="updates" />}
        {current?.id === 'data' && <>
          <h3 className="um-settings-group-title">{t("导出与保留")}</h3><section className="um-settings-group"><div className="um-settings-row"><div><span>{t("导出个人数据")}</span></div><MorphButton type="button" variant="outline" disabled={!!busy} onClick={() => void exportData()}
            status={busy === 'export' ? 'loading' : exportFailed ? 'error' : 'idle'}
            idleLabel={<><DownloadSimple size={16} aria-hidden="true" />{t("下载我的数据")}</>}
            loadingLabel={t("导出中…")} errorLabel={t("重试导出")} /></div></section>
          <h3 className="um-settings-group-title">{t("隐私与账户")}</h3><section className="um-settings-group"><div className="um-settings-row"><div><span>{t("笔记参考权限")}</span></div><Button variant="outline" onClick={() => setSection('notes')}>{t("管理")}</Button></div><div className="um-settings-row"><span>{t("账户与注销")}</span><Button variant="outline" onClick={() => setSection('account')}>{t("前往账户")}</Button></div></section>
          <div className="um-settings-legal"><Link to="/privacy">{t("隐私政策")}</Link><Link to="/terms">{t("用户协议")}</Link></div>
        </>}
      </div>}
    </main>
    <Dialog open={!!editing} onOpenChange={open => { if (!open && !busy) closeEditor(); }}>
      <DialogContent compact={editing !== 'profile'} showClose={!busy} className="um-settings-edit-dialog">
        <DialogHeader>
          <DialogTitle className="text-lg">{editing === 'profile' ? t("修改个人资料") : editing === 'email' ? t("修改邮箱") : t(noPassword ? '设置密码' : '修改密码')}</DialogTitle>
          <DialogDescription>{t("保存后更新账户资料，取消不会更改当前信息。")}</DialogDescription>
        </DialogHeader>
        {editing === 'profile' && <form onSubmit={event => void handleSaveProfile(event)}>
          <h3 className="um-settings-group-title">{t("个人信息")}</h3>
          <section className="um-settings-group" aria-label={t("个人信息")}>
            <div className="um-settings-row um-settings-profile-summary"><Avatar className="h-14 w-14"><AvatarImage src={previewUrl} className="object-cover" alt={t("头像预览")} /><AvatarFallback>{(profile.nickname || user?.username || '?')[0]}</AvatarFallback></Avatar><div><strong>{user?.nickname || user?.username}</strong></div></div>
            <div className="um-settings-row"><div><label htmlFor="settings-nickname">{t("昵称")}</label></div><Input id="settings-nickname" disabled={!!busy} value={profile.nickname} onChange={event => setProfile({ ...profile, nickname: event.target.value })} autoComplete="nickname" /></div>
            <div className="um-settings-row"><div><span>{t("登录账号")}</span></div><span className="um-settings-value">{user?.username}</span></div>
            <div className="um-settings-row um-settings-row-top"><div><label htmlFor="settings-bio">{t("个人简介")}</label></div><textarea id="settings-bio" disabled={!!busy} className="um-focus-field" value={profile.bio} onChange={event => setProfile({ ...profile, bio: event.target.value })} rows={4} placeholder={t("写下你的学习目标与兴趣…")} /></div>
          </section>
          <h3 className="um-settings-group-title">{t("头像")}</h3>
          <section className="um-settings-group" aria-label={t("头像设置")}>
            <div className="um-settings-row">
              <input hidden ref={avatarInput} type="file" accept="image/jpeg,image/png,image/webp" onChange={event => {
                const file = event.target.files?.[0];
                event.target.value = '';
                if (!file) return;
                if (file.size > 10 * 1024 * 1024) { toast.error(t('头像不能超过 10 MB。')); return; }
                setPhoto({ file, url: URL.createObjectURL(file) });
                setRemovePhoto(false);
              }} />
              <Button type="button" variant="outline" disabled={!!busy} onClick={() => avatarInput.current?.click()}>{photoUrl ? t('更换图片') : t('上传头像')}</Button>
              {photoUrl && <Button type="button" variant="ghost" disabled={!!busy} onClick={() => { setPhoto(null); setRemovePhoto(true); }}>{t('使用生成头像')}</Button>}
            </div>
            {!photoUrl && <>
              <div className="um-settings-row"><label htmlFor="settings-avatar-style">{t("头像风格")}</label><SelectField id="settings-avatar-style" disabled={!!busy} value={avatar.style} onValueChange={value => setAvatar({ ...avatar, style: value })}>{Object.entries(AVATAR_STYLES).map(([id, label]) => <SelectOption key={id} value={id}>{t(label)}</SelectOption>)}</SelectField></div>
              <div className="um-settings-row"><div><label htmlFor="settings-avatar-seed">{t("头像特征")}</label></div><div className="um-settings-control"><Input id="settings-avatar-seed" disabled={!!busy} value={avatar.seed} onChange={event => setAvatar({ ...avatar, seed: event.target.value })} /><button type="button" className="um-settings-icon-button" disabled={!!busy} aria-label={t("随机生成头像")} onClick={() => setAvatar({ ...avatar, seed: Math.random().toString(36).substring(7) })}><ArrowCounterClockwise size={17} /></button></div></div>
            </>}
          </section>
          <DialogFooter className="mt-4">
            <Button type="button" variant="outline" disabled={!!busy} onClick={closeEditor}>{t("取消")}</Button>
            <MorphButton type="submit" disabled={!!busy}
              status={busy === 'profile' && profileSave !== 'success' ? 'loading' : profileSave}
              idleLabel={<><FloppyDisk size={16} aria-hidden="true" />{t("保存个人资料")}</>}
              loadingLabel={t('保存中…')} successLabel={t('已保存')} errorLabel={t('重试保存')} />
          </DialogFooter>
        </form>}

        {editing === 'email' && <form onSubmit={event => void handleUpdateEmail(event)}>
          <Input id="settings-email" type="email" aria-label={t("新邮箱地址")} value={email} required onChange={event => { setEmail(event.target.value); setCode(''); }} placeholder={t("新邮箱地址")} autoComplete="email" spellCheck={false} />
          {verification('change_email')}
          <DialogFooter className="mt-4">
            <Button type="button" variant="outline" disabled={!!busy} onClick={closeEditor}>{t("取消")}</Button>
            <MorphButton type="submit" disabled={!!busy || !email.trim() || unchangedEmail || !code}
              status={emailSave === 'success' ? 'success' : busy === 'email' ? 'loading' : emailSave}
              idleLabel={t("更新邮箱")} loadingLabel={t("更新中…")} successLabel={t("邮箱已更新")} errorLabel={t("重试更新")} />
          </DialogFooter>
        </form>}
        {editing === 'password' && <form onSubmit={event => void handleUpdatePassword(event)}>
          {noPassword ? verification('first_password') : <label className="grid gap-2 text-sm">{t("当前密码")}<Input id="settings-old-password" type="password" value={passwords.old} onChange={event => setPasswords({ ...passwords, old: event.target.value })} required autoComplete="current-password" /></label>}
          <label className="mt-3 grid gap-2 text-sm">{t("新密码")}<Input id="settings-new-password" type="password" value={passwords.new} onChange={event => setPasswords({ ...passwords, new: event.target.value })} required minLength={6} autoComplete="new-password" /></label>
          <DialogFooter className="mt-4">
            <Button type="button" variant="outline" disabled={!!busy} onClick={closeEditor}>{t("取消")}</Button>
            <Button type="submit" disabled={!!busy || !(noPassword ? code : passwords.old) || passwords.new.length < 6}>{busy === 'password' ? t("更新中…") : t("更新密码")}</Button>
          </DialogFooter>
        </form>}
      </DialogContent>
    </Dialog>
    <AlertDialog open={deleteOpen} onOpenChange={open => { if (busy === 'delete') return; setDeleteOpen(open); setCode(''); setSentTo(''); if (!open) setDeletePassword(''); }}><AlertDialogContent onCloseAutoFocus={event => { event.preventDefault(); deleteTriggerRef.current?.focus(); }}><form onSubmit={event => void deleteAccount(event)}><AlertDialogHeader><AlertDialogTitle>{t("确认注销账户？")}</AlertDialogTitle><AlertDialogDescription>{t("注销后无法恢复账户。请先导出需要保留的数据。")}</AlertDialogDescription></AlertDialogHeader>{noPassword ? verification('delete_account') : <label className="um-settings-delete-password" htmlFor="settings-delete-password">{t("当前密码")}<Input id="settings-delete-password" type="password" value={deletePassword} onChange={event => setDeletePassword(event.target.value)} required autoComplete="current-password" /></label>}<AlertDialogFooter><AlertDialogCancel type="button" disabled={busy === 'delete'}>{t("取消")}</AlertDialogCancel><Button type="submit" variant="destructive" disabled={!!busy || !(noPassword ? code : deletePassword)}>{busy === 'delete' ? t("正在注销…") : t("确认注销账户")}</Button></AlertDialogFooter></form></AlertDialogContent></AlertDialog>
  </div>;
};
