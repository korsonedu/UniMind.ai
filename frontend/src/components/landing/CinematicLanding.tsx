import { useEffect, useMemo, useRef } from 'react';
import { setLocale, t, useLocale } from '@/i18n';
import { COPYRIGHT_YEAR } from '@/constants/version';
import markup from './cinematicLanding.html?raw';
import { mountCinematicLanding } from './cinematicLandingMotion.js';
import { englishLandingCopy, landingScreenshot } from './cinematicLandingEnglish';
import '@/styles/cinematicLanding.css';

function landingContent(english: boolean) {
  if (!english) return { __html: markup.replace('{COPYRIGHT_YEAR}', String(COPYRIGHT_YEAR)) };

  const template = document.createElement('template');
  template.innerHTML = markup;
  const walker = document.createTreeWalker(template.content, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const source = node.textContent?.trim() ?? '';
    if (Object.hasOwn(englishLandingCopy, source)) node.textContent = node.textContent!.replace(source, englishLandingCopy[source]);
  }
  for (const attribute of ['aria-label', 'alt', 'data-headline', 'data-caption']) {
    template.content.querySelectorAll(`[${attribute}]`).forEach(element => {
      const source = element.getAttribute(attribute) ?? '';
      if (Object.hasOwn(englishLandingCopy, source)) element.setAttribute(attribute, englishLandingCopy[source]);
    });
  }
  template.content.querySelector('.landing-language')?.setAttribute('lang', 'zh-CN');
  template.content.querySelector('.gallery-image')?.setAttribute('src', landingScreenshot('lesson', true));
  template.content.querySelectorAll('a[data-report-link]').forEach(link => {
    link.setAttribute('href', '/technical-report/?lang=en');
  });
  return { __html: template.innerHTML.replace('{COPYRIGHT_YEAR}', String(COPYRIGHT_YEAR)) };
}

export function CinematicLanding() {
  const root = useRef<HTMLDivElement>(null);
  const refocusLanguage = useRef(false);
  const locale = useLocale();
  const english = locale === 'en';
  const content = useMemo(() => landingContent(english), [english]);

  useEffect(() => {
    if (!root.current) return;
    const title = english ? 'UniMind.ai | Turn AI into human wisdom' : 'UniMind.ai｜将人工智能转化为人类智慧';
    document.title = title;
    const unmount = mountCinematicLanding(root.current, english, () => {
      refocusLanguage.current = true;
      setLocale(english ? 'zh-CN' : 'en');
    });
    if (refocusLanguage.current) {
      root.current.querySelector<HTMLButtonElement>('.landing-language')?.focus({ preventScroll: true });
      refocusLanguage.current = false;
    }
    return () => {
      unmount();
      if (document.title === title) document.title = t('UniMind.ai 智能学习平台');
    };
  }, [english]);

  return <div ref={root} lang={locale} className="cinematic-landing" dangerouslySetInnerHTML={content} />;
}
