import { App } from '@capacitor/app';
import { useQuery } from '@tanstack/react-query';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { t } from '@/i18n';
import { PRODUCTION_ORIGIN } from '@/lib/serverConfig';

const versionParts = (version: unknown) => typeof version === 'string' && /^\d+\.\d+\.\d+$/.test(version)
  ? version.split('.').map(Number) : null;

export function AndroidUpdateSettings() {
  const installed = useQuery({ queryKey: ['android-app-info'], queryFn: () => App.getInfo(), staleTime: Infinity });
  const update = useQuery({
    queryKey: ['android-app-update', installed.data?.version],
    enabled: false,
    retry: false,
    queryFn: async ({ signal }) => {
      const { data } = await axios.get(`${PRODUCTION_ORIGIN}/api/desktop-release/`, { signal, timeout: 10000 });
      const release = data?.android;
      if (!release) return { unavailable: true } as const;
      const current = versionParts(installed.data?.version);
      const latest = versionParts(release.version);
      if (!current || !latest) throw new Error('Invalid Android release version');
      const filename = `UniMind-${release.version}-android.apk`;
      const website = `${PRODUCTION_ORIGIN}/static/android/${release.version}/${filename}`;
      const github = `https://github.com/korsonedu/UniMind.ai/releases/download/android-v${release.version}/${filename}`;
      if (release.url !== website && release.url !== github) throw new Error('Invalid Android release URL');
      const difference = latest.map((part, index) => part - current[index]).find(Boolean) ?? 0;
      return difference > 0 ? { version: release.version as string, url: release.url as string, prerelease: release.prerelease === true } : null;
    },
  });
  const release = update.isSuccess && !update.isFetching ? update.data : null;
  const status = installed.isError || update.isError ? t('更新检查失败') : update.isFetching ? t('正在检查更新…')
    : release?.unavailable ? t('暂无对应安装包') : release?.version ? `${t('发现新版本')} · v${release.version}${release.prerelease ? t(' · 预发布版') : ''}`
      : update.isSuccess ? t('当前已是最新版本') : '';

  return <>
    <h3 className="um-settings-group-title">{t('应用更新')}</h3>
    <section className="um-settings-group" aria-label={t('应用更新')}>
      <div className="um-settings-row"><span>{t('当前版本')}</span>
        <span className="um-settings-value">{installed.data ? `v${installed.data.version} (${installed.data.build})` : '—'}</span>
      </div>
      <div className="um-settings-row um-settings-server">
        <p role="status">{status}</p>
        {release?.url ? <Button asChild variant="outline"><a href={release.url}>{t('下载更新')}</a></Button>
          : <Button variant="outline" disabled={installed.isFetching || update.isFetching}
            onClick={() => void (installed.isError ? installed.refetch() : update.refetch())}>{t('检查更新')}</Button>}
      </div>
      {release?.url && <div className="um-settings-row"><p>{t('下载完成后打开安装包，按 Android 提示确认安装。')}</p></div>}
    </section>
  </>;
}
