import { ArrowLeft } from '@phosphor-icons/react';
import type { TeachingMarker } from '@/hooks/useAgentConversation';
import { Button } from './ui/button';

export function UlpTeaching({ lesson, onBack, onAction, disabled }: {
  lesson: TeachingMarker;
  onBack: () => void;
  onAction: (text: string, intent: 'show' | 'try') => void;
  disabled: boolean;
}) {
  const verifying = lesson.module === 'verify';
  const show = verifying ? '看示范，转为练习' : lesson.module === 'explain' ? '换个讲法' : '做给我看';
  return <header className="flex flex-wrap items-center gap-1 border-b px-3 py-2">
    <Button size="sm" variant="ghost" onClick={onBack}><ArrowLeft />知识图谱</Button>
    <span className="min-w-24 flex-1 truncate px-2 text-sm font-medium" title={lesson.title}>
      {lesson.title}{lesson.transfer_title && ' → ' + lesson.transfer_title}
    </span>
    <div className="ml-auto flex">
      <Button size="sm" variant="ghost" disabled={disabled} onClick={() => onAction(show, 'show')}>{show}</Button>
      {!verifying && <Button size="sm" variant="ghost" disabled={disabled}
        onClick={() => onAction('我自己试试', 'try')}>我自己试试</Button>}
    </div>
  </header>;
}
