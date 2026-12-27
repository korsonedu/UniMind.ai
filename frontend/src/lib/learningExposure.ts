import api, { backgroundRequest } from './api';
import { spaceStorageKey } from './activeWorkspace';

type Surface = 'chat_card' | 'hint_reply' | 'recheck_card' | 'practice_card' | 'ulp_reply';
const reported = new Set<string>();

export function visibleExposure(messageId?: number, surface?: Surface, cardType = '') {
  if (!messageId || !surface) return;
  const key = spaceStorageKey([messageId, surface, cardType].join(':'));
  if (reported.has(key)) return;
  return (node: HTMLElement | null) => {
    if (!node) return;
    let visible = false;
    let disposed = false;
    let retries = 0;
    let timer: number;
    const send = () => {
      if (disposed || !visible || document.hidden || reported.has(key) ||
          node.checkVisibility?.({ visibilityProperty: true, opacityProperty: true }) === false) return;
      reported.add(key);
      void api.post('/ai/learning/exposure/present/', { message_id: messageId, surface, card_type: cardType },
        backgroundRequest).catch(() => {
          reported.delete(key);
          if (!disposed && retries++ < 2) timer = window.setTimeout(send, retries * 5000);
        });
    };
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting && entry.intersectionRatio > 0;
      if (visible) timer = window.setTimeout(send, 350);
    }, { threshold: [0, 0.01] });
    observer.observe(node);
    window.addEventListener('online', send);
    document.addEventListener('visibilitychange', send);
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      observer.disconnect();
      window.removeEventListener('online', send);
      document.removeEventListener('visibilitychange', send);
    };
  };
}
