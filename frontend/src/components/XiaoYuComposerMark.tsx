import { useEffect, useRef } from 'react';
import { UniMindBrandMark } from '@/components/MobileNavPrimitives';

export function XiaoYuComposerMark() {
  const markRef = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const mark = markRef.current;
    if (!mark) return;
    const track = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse') return;
      const bounds = mark.getBoundingClientRect();
      const centerX = bounds.left + bounds.width / 2;
      const centerY = bounds.top + bounds.height / 2;
      const x = Math.min(window.innerWidth, Math.max(0, event.clientX)) - centerX;
      const y = Math.min(window.innerHeight, Math.max(0, event.clientY)) - centerY;
      const horizontal = x / Math.max(1, x < 0 ? centerX : window.innerWidth - centerX);
      const vertical = y / Math.max(1, y < 0 ? centerY : window.innerHeight - centerY);
      mark.style.setProperty('--xiaoyu-x', `${4 * horizontal}px`);
      mark.style.setProperty('--xiaoyu-y', `${2.8 * vertical}px`);
      mark.style.setProperty('--xiaoyu-tilt', `${13 * horizontal}deg`);
    };
    const leave = (event: PointerEvent) => { if (!event.relatedTarget) track(event); };
    window.addEventListener('pointermove', track, { passive: true, capture: true });
    window.addEventListener('pointerout', leave, { passive: true, capture: true });
    return () => {
      window.removeEventListener('pointermove', track, true);
      window.removeEventListener('pointerout', leave, true);
    };
  }, []);

  return <span ref={markRef} className="um-agent-first-xiaoyu" aria-hidden="true"><UniMindBrandMark size={64} /></span>;
}
