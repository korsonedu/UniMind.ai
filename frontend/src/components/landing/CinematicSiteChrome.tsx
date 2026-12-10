import { COPYRIGHT_YEAR } from '@/constants/version';
import { setLocale } from '@/i18n';
import { englishLandingCopy } from './cinematicLandingEnglish';

const homeAnchorLinks = [
  ['#works', '探索小宇'],
  ['#architecture', '架构'],
  ['#philosophy', '理念'],
] as const;

const siteLinks = [
  ['/enterprise', '解决方案'],
  ['/resources', '文档'],
  ['/blog', 'Blog'],
] as const;

function label(text: string, english: boolean) {
  return english ? englishLandingCopy[text] ?? text : text;
}

export function CinematicSiteHeader({ english, current = 'home' }: { english: boolean; current?: 'home' | 'enterprise' | 'resources' | 'blog' }) {
  const home = current === 'home';
  const homeHref = home ? '#top' : '/product';
  return <header className="site-header">
    <div className="wrap header-row">
      <a href={homeHref} className="brand" aria-label={label('UniMind.ai 首页', english)}>
        <img src="/unimind-wordmark.webp" width="600" height="108" alt="" />
      </a>
      <nav className="header-links" aria-label={label('主导航', english)}>
        {homeAnchorLinks.map(([hash, text]) => (
          <a
            key={hash}
            href={home ? hash : `/product${hash}`}
            className={hash === '#works' ? 'site-anchor-primary' : 'site-anchor-secondary'}
          >
            {label(text, english)}
          </a>
        ))}
        <span className="header-links-divider" aria-hidden="true" />
        {siteLinks.map(([href, text]) => (
          <a
            key={href}
            href={href}
            className="site-page-link"
            aria-current={href === `/${current}` ? 'page' : undefined}
          >
            {label(text, english)}
          </a>
        ))}
      </nav>
      <div className="header-actions">
        <button type="button" className="landing-language" aria-label={label('切换到 English', english)} lang={english ? 'zh-CN' : 'en'} onClick={() => setLocale(english ? 'zh-CN' : 'en')}>
          {label('English', english)}
        </button>
        <a href="/login">{label('登录', english)}</a>
        <a href="/login" className="button small matte">{label('开始体验', english)}</a>
      </div>
    </div>
  </header>;
}

export function CinematicSiteFooter({ english, home = false }: { english: boolean; home?: boolean }) {
  return <footer className="site-footer">
    <div className="wrap footer-row">
      <span>{label('© {COPYRIGHT_YEAR} 北京融知高科 · UniMind.ai', english).replace('{COPYRIGHT_YEAR}', String(COPYRIGHT_YEAR))}</span>
      <div className="footer-links">
        {siteLinks.map(([href, text]) => <a key={href} href={href}>{label(text, english)}</a>)}
        <a href={home ? '/#philosophy' : '/product#philosophy'}>{label('了解我们', english)}</a>
        <a href="https://beian.miit.gov.cn/" target="_blank" rel="noopener noreferrer">{label('京ICP备2023012726号-2', english)}</a>
        <a href="/terms">{label('用户协议', english)}</a>
        <a href="/privacy">{label('隐私政策', english)}</a>
      </div>
    </div>
  </footer>;
}
