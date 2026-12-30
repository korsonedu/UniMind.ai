import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { t } from '@/i18n';
import { useAgentReply } from '@/pages/xiaoyu/visuals/agentReplyContext';

export function LessonRail({ children, message, presenting, saved }: {
  children: ReactNode; message: number; presenting?: boolean; saved?: number | null;
}) {
  const root = useRef<HTMLDivElement>(null);
  const { explainStep, chooseLessonStep } = useAgentReply();
  const [steps, setSteps] = useState<{ y: number; text: string; node: HTMLElement }[]>([]);
  const [review, setReview] = useState<number | undefined>(saved ?? undefined);
  const [visits, setVisits] = useState<Record<number, number>>({});
  useLayoutEffect(() => {
    const rail = root.current!;
    const lesson = rail.firstElementChild!;
    const observer = new ResizeObserver(() => {
      const top = rail.getBoundingClientRect().top;
      const rows = Array.from(lesson.children as HTMLCollectionOf<HTMLElement>)
        .filter(row => row.offsetHeight && row.textContent?.trim())
        .map(node => ({ node, y: node.getBoundingClientRect().top - top + 12, text: node.innerText.slice(0, 800) }));
      setSteps(rows);
    });
    observer.observe(lesson);
    return () => observer.disconnect();
  }, [message]);
  const last = steps.length - 1;
  const active = review != null && review < last ? review : last;
  const choose = (index: number) => {
    if (index !== active && index < last) setVisits(prev => ({ ...prev, [index]: (prev[index] ?? 0) + 1 }));
    setReview(index < last ? index : undefined);
    chooseLessonStep?.(message, index < last ? index : null);
    steps[index].node.scrollIntoView({ block: index === last ? 'nearest' : 'center' });
  };
  return <div className="um-lesson-track" ref={root} data-board-review={presenting && active < last || undefined}>
    {children}
    {last > 0 && <nav aria-label={t('讲解进度')} style={{ top: steps[0].y, height: steps[last].y - steps[0].y }}>
      {steps.map(({ y, text }, index) => <button key={index} type="button" title={text}
        aria-label={t('回看第 {0} 步', { 0: index + 1 })} aria-current={index === active ? 'step' : undefined}
        style={{ top: y - steps[0].y }} onClick={() => choose(index)} />)}
    </nav>}
    {active < last && <div className="not-prose flex flex-wrap gap-3 py-1 text-xs text-primary">
      <button onClick={() => choose(last)}>{t('回到讲解进度')}</button>
      {explainStep && (visits[active] ?? 0) >= 2 && <>
        <button onClick={() => explainStep(message, steps[active].text, false)}>{t('换个例子')}</button>
        <button onClick={() => explainStep(message, steps[active].text, true)}>{t('补充前置知识')}</button>
      </>}
    </div>}
  </div>;
}
