const RELEASE_URL = 'https://unimind-ai.com';
const DEV_URL = 'http://127.0.0.1:5173';
const PREVIEW_URL = 'http://127.0.0.1:5175/api/ai/dsh-preview/student-b/';
export const PREVIEW_NAME = 'UniMind Preview';

type DesktopRuntime = {
  isPackaged: boolean;
  name: string;
  env: NodeJS.ProcessEnv;
};

export function previewMode({ isPackaged, name, env }: DesktopRuntime): boolean {
  return isPackaged ? name === PREVIEW_NAME : env.UNIMIND_DESKTOP_PREVIEW === '1';
}

export function entryUrl(runtime: DesktopRuntime, startupPage: string): string {
  const { isPackaged, env } = runtime;
  if (!isPackaged) return env.UNIMIND_DESKTOP_URL || (previewMode(runtime) ? PREVIEW_URL : DEV_URL);

  const site = (previewMode(runtime) && env.UNIMIND_PREVIEW_SITE_URL) || RELEASE_URL;
  const login = new URL('/login', site);
  login.searchParams.set('next', startupPage);
  return login.href;
}
