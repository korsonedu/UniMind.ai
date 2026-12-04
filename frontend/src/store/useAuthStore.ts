import { setActiveWorkspace, spaceStorageKey } from '@/lib/activeWorkspace';
import { setLocale, t, type Locale } from '@/i18n';
import { toast } from 'sonner';
import { create } from 'zustand';
import { Preferences } from '@capacitor/preferences';
import { useDesktopStore } from '@/lib/desktop';
import { clearConversationRecovery } from '@/lib/conversationRecovery';
import { persist } from 'zustand/middleware';
import { useInstitutionStore } from './useInstitutionStore';
import { useExamActivityStore } from './useExamActivityStore';
import { useChatUnreadStore } from './useChatUnreadStore';
import { resetOfflineCache } from '@/lib/offlineData';
import { isNativePlatform, registerAuthTokenAccessor } from '@/lib/serverConfig';
import { setNativeOffline } from '@/lib/offlineSession';

const NATIVE_TOKEN_KEY = 'unimind_native_auth_token';
let authEpoch = 0;

let nativeTokenWrite: Promise<void> = Promise.resolve();
export function flushNativeToken(): Promise<void> { return nativeTokenWrite; }
function syncNativeToken(token: string | null, refreshToken: string | null = null): void {
  if (!isNativePlatform()) return;
  nativeTokenWrite = nativeTokenWrite.catch(() => {}).then(() => token
    ? Preferences.set({ key: NATIVE_TOKEN_KEY, value: refreshToken ? JSON.stringify({ token, refreshToken }) : token })
    : Preferences.remove({ key: NATIVE_TOKEN_KEY }));
  void nativeTokenWrite.catch(() => { toast.error(t('无法保存登录状态，重启后请重新登录')); });
}

interface User {
  id: number;
  account_id?: number;
  workspace_id?: number | null;
  username: string;
  email?: string;
  nickname: string;
  role: 'student' | 'admin';
  avatar_url: string;
  avatar_style: string;
  avatar_seed: string;
  bio: string;
  preferred_language?: Locale | '';
  allow_broadcast: boolean;
  show_others_broadcast: boolean;
  is_member: boolean;
  membership_tier?: string;
  personal_plan?: string;
  membership_expires_at?: string;
  membership_source?: string;
  has_completed_initial_assessment: boolean;
  current_task?: string;
  current_timer_end?: string;
  today_focused_minutes?: number;
  today_completed_tasks?: unknown[];
  institution?: {
    id: number;
    name: string;
    slug: string;
    plan: string;
    plan_label: string;
    is_plan_active: boolean;
    max_students: number;
    student_count: number;
    invite_slug: string;
  } | null;
  institution_id?: number;
  institution_role?: string;
  is_admin?: boolean;
  is_institution_admin?: boolean;
  is_institution_owner?: boolean;
  is_institution_teacher?: boolean;
  tour_dismissed_at?: string | null;
  tour_panel_dismissed_at?: string | null;
}

let languageUserId: number | null = null;

interface AuthState {
  user: User | null;
  token: string | null;
  refreshToken: string | null;
  tokenHydrated: boolean;
  setAuth: (user: User, token?: string | null, refreshToken?: string) => void;
  logout: (options?: { preserveDesktop?: boolean }) => void;
  updateUser: (user: Partial<User>) => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      user: null,
      token: null,
      refreshToken: null,
      tokenHydrated: !isNativePlatform(),
      setAuth: (user, token, refreshToken) => {
        const previousId = get().user?.id;
        if (languageUserId !== user.id) {
          languageUserId = user.id;
          if (user.preferred_language === 'en' || user.preferred_language === 'zh-CN') setLocale(user.preferred_language);
        }
        const nextToken = token === undefined ? get().token : (token || null);
        const nextRefreshToken = token === undefined ? get().refreshToken : (token && isNativePlatform() ? refreshToken ?? null : null);
        if (token !== undefined) {
          authEpoch += 1;
          syncNativeToken(nextToken, nextRefreshToken);
        }
        set({ user, token: nextToken, refreshToken: nextRefreshToken, tokenHydrated: true });
        if (previousId !== user.id) {
          useChatUnreadStore.getState().reset();
          resetOfflineCache();
        }
      },
      logout: (options) => {
        setActiveWorkspace(null);
        languageUserId = null;
        setNativeOffline(false);
        authEpoch += 1;
        syncNativeToken(null);
        useDesktopStore.setState({ state: null, error: null });
        if (!options?.preserveDesktop) {
          const userId = get().user?.id;
          if (userId) clearConversationRecovery(userId);
          void window.unimindDesktop?.logout().catch(() => {});
        }
        set({ user: null, token: null, refreshToken: null, tokenHydrated: true });
        useInstitutionStore.getState().clear();
        useExamActivityStore.getState().clear();
        useChatUnreadStore.getState().reset();
        resetOfflineCache();
      },
      updateUser: (updatedUser) => set((state) => ({
        user: state.user ? { ...state.user, ...updatedUser } : null
      })),
    }),
    {
      name: spaceStorageKey('auth-storage'),
      partialize: (state) => ({ user: state.user }),
    }
  )
);

let nativeHydrationPromise: Promise<void> | null = null;

export function acceptNativeRefresh(refreshToken: string, token: string): boolean {
  if (useAuthStore.getState().refreshToken !== refreshToken) return false;
  useAuthStore.setState({ token });
  syncNativeToken(token, refreshToken);
  return true;
}

/**
 * Hydrates the native Capacitor token stored in SharedPreferences into memory
 * without ever writing tokens to web localStorage.
 */
export function hydrateNativeAuth(): Promise<void> {
  if (!isNativePlatform()) {
    if (!useAuthStore.getState().tokenHydrated) {
      useAuthStore.setState({ tokenHydrated: true });
    }
    return Promise.resolve();
  }
  if (!nativeHydrationPromise) {
    const startEpoch = authEpoch;
    nativeHydrationPromise = Preferences.get({ key: NATIVE_TOKEN_KEY })
      .then(({ value }) => {
        if (startEpoch !== authEpoch) {
          useAuthStore.setState({ tokenHydrated: true });
          return;
        }
        const saved = value?.startsWith('{') ? JSON.parse(value) : { token: value, refreshToken: null };
        useAuthStore.setState({
          token: typeof saved?.token === 'string' ? saved.token : null,
          refreshToken: typeof saved?.refreshToken === 'string' ? saved.refreshToken : null,
          tokenHydrated: true,
        });
      })
      .catch(() => {
        if (startEpoch !== authEpoch) return;
        useAuthStore.setState({ user: null, token: null, refreshToken: null, tokenHydrated: true });
        toast.error(t('无法读取已保存的登录状态，请重新登录'));
      });
  }
  return nativeHydrationPromise;
}

registerAuthTokenAccessor(() => useAuthStore.getState().token);
void hydrateNativeAuth();

// Clear in-memory state when 401 interceptor fires
window.addEventListener('auth:logout', () => {
  useAuthStore.getState().logout({ preserveDesktop: true });
});
