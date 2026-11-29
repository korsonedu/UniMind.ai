import { t, useLocale } from '@/i18n';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, CaretDown, DownloadSimple } from '@phosphor-icons/react';

type DesktopPlatform = 'mac' | 'windows';
type Platform = DesktopPlatform | 'android';
type ReleaseInfo = { version: string; prerelease: boolean };
type Release = ReleaseInfo & {
  packages: Partial<Record<DesktopPlatform, string>>;
  android?: ReleaseInfo & { url: string };
};
const platforms = {
  mac: { name: 'macOS', label: 'macOS · Apple 芯片' },
  windows: { name: 'Windows', label: 'Windows · x64' },
  android: { name: 'Android', label: 'Android · APK' },
};

function detectPlatform(): Platform | null {
  const agent = navigator.userAgent;
  if (/Android/i.test(agent)) return 'android';
  if (/iPhone|iPad|iPod/i.test(agent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)) return null;
  if (/Windows/i.test(agent)) return 'windows';
  if (/Mac/i.test(agent)) return 'mac';
  return null;
}

export function LandingDownload({ entry }: { entry: string }) {
  useLocale();
  const [platform] = useState(detectPlatform);
  const [release, setRelease] = useState<Release | null>(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`${import.meta.env.VITE_API_URL || '/api'}/desktop-release/`, { signal: controller.signal, cache: 'no-store' })
      .then(response => {
        if (!response.ok) throw new Error('Release unavailable');
        return response.json() as Promise<Release>;
      })
      .then(setRelease)
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [attempt]);

  const urls = { ...release?.packages, android: release?.android?.url };
  const url = platform ? urls[platform] : undefined;
  const current = platform === 'android' ? release?.android : release;

  return <div className="landing-download" id="download">
    <div className="landing-hero-actions">
      <Link to={entry} className="landing-button">{t('开始对话')}<ArrowUpRight size={18} /></Link>
      {platform && (url ? <a href={url} className="landing-button landing-button-secondary" download>
        <DownloadSimple size={18} />{t('下载')} {platforms[platform].name} {t('版')}
      </a> : <button className="landing-button landing-button-secondary" disabled>
        <DownloadSimple size={18} />{error ? t('下载暂不可用') : !release ? t('获取最新版本…') : t('暂无对应安装包')}
      </button>)}
    </div>
    <details className="landing-download-options">
      <summary>{t(platform ? '下载其他版本' : '选择下载版本')}<CaretDown size={12} /></summary>
      <ul>
        {(Object.keys(platforms) as Platform[]).filter(value => value !== platform).map(value => <li key={value}>
          {urls[value] ? <a href={urls[value]} download>{t(platforms[value].label)}<DownloadSimple size={15} /></a>
            : <span>{t(platforms[value].label)} <small>{t(error ? '下载暂不可用' : release ? '暂无对应安装包' : '获取最新版本…')}</small></span>}
        </li>)}
      </ul>
    </details>
    {error || (platform && url && current) ? <p className="landing-download-note" aria-live="polite">
      {error ? <>{t('暂时无法获取最新版本，')}<button type="button" onClick={() => { setError(false); setAttempt(value => value + 1); }}>{t('重试')}</button></>
        : <>v{current?.version}{current?.prerelease && t(' · 预发布版')}{platform === 'mac' && t(' · 适用于 M 系列芯片，Intel Mac 暂不支持')}</>}
    </p> : null}
  </div>;
}
