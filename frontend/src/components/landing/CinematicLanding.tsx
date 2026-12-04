import { useEffect, useRef } from 'react';
import { setLocale, t } from '@/i18n';
import { COPYRIGHT_YEAR } from '@/constants/version';
import markup from './cinematicLanding.html?raw';
import { mountCinematicLanding } from './cinematicLandingMotion.js';
import '@/styles/cinematicLanding.css';

const content = { __html: markup.replace('{COPYRIGHT_YEAR}', String(COPYRIGHT_YEAR)) };
const title = 'UniMind.ai｜将人工智能转化为人类智慧';

export function CinematicLanding() {
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!root.current) return;
    document.title = title;
    const unmount = mountCinematicLanding(root.current, () => setLocale('en'));
    return () => {
      unmount();
      if (document.title === title) document.title = t('UniMind.ai 智能学习平台');
    };
  }, []);

  return <div ref={root} className="cinematic-landing" dangerouslySetInnerHTML={content} />;
}
