import { LanguageSelect } from './LanguageSelect';
import { UniMindBrandMark } from './MobileNavPrimitives';
import { t, useLocale } from '@/i18n';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft } from '@phosphor-icons/react';
import '@/styles/auth.css';

interface AuthLayoutProps {
  children: ReactNode;
  title: string;
  subtitle?: ReactNode;
  footer?: ReactNode;
  focused?: boolean;
  phoneLogin?: boolean;
  hideLegal?: boolean;
  accountForm?: 'login' | 'register' | 'desktop-authorize';
}

export const AuthLayout = ({ children, title, subtitle, footer, focused = false, phoneLogin = false, hideLegal = false, accountForm }: AuthLayoutProps) => {
  useLocale();
  return (
  <div className={`um-auth-shell${window.unimindDesktop ? ' um-auth-native' : ''}${focused ? ' um-auth-login' : ''}${phoneLogin ? ' um-auth-phone-login' : ''}${accountForm ? ' um-auth-account-form' : ''}${accountForm === 'register' ? ' um-auth-compact' : ''}`}>
    <header className="um-auth-topbar">
      <div className="um-auth-mobile-brand" aria-label="UniMind.ai">
        <span className="um-auth-mobile-brand-mark"><UniMindBrandMark size={20} /></span>
        <span className="um-auth-wordmark">UniMind<span>.ai</span></span>
      </div>
      {!focused && <Link to="/" className="um-auth-wordmark um-auth-desktop-wordmark" aria-label={t('UniMind.ai 首页')}>UniMind<span>.ai</span></Link>}
      <div className="inline-flex items-center gap-4"><LanguageSelect />
      {!focused && !window.unimindDesktop && <Link to="/" className="um-auth-home"><ArrowLeft size={16} aria-hidden="true" />{t('返回首页')}</Link>}</div>
    </header>
    <main className="um-auth-main">
      <section className="um-auth-panel" aria-labelledby="auth-title">
        {!phoneLogin && <div className="um-auth-mark">
          <img className="um-auth-mark-img" src="/unimind_logo_small.png" alt="" width="56" height="56" />
          <span className="um-auth-mark-vector" aria-hidden="true"><UniMindBrandMark size={28} /></span>
          {focused && <span className="um-auth-wordmark">UniMind<span>.ai</span></span>}
        </div>}
        <h1 id="auth-title">{title}</h1>
        {subtitle && <p className="um-auth-subtitle">{subtitle}</p>}
        <div className="um-auth-fields">{children}</div>
        {footer && <div className="um-auth-footer">{footer}</div>}
      </section>
    </main>
    {!hideLegal && (
      <footer className="um-auth-legal">
        <Link to="/terms" target={window.unimindDesktop ? '_blank' : undefined}>{t('用户协议')}</Link>
        <span aria-hidden="true">·</span>
        <Link to="/privacy" target={window.unimindDesktop ? '_blank' : undefined}>{t('隐私政策')}</Link>
      </footer>
    )}
  </div>
);
};
