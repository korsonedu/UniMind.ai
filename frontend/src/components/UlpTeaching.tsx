import { ArrowLeft } from '@phosphor-icons/react';
import type { TeachingMarker } from '@/hooks/useAgentConversation';
import { Button } from './ui/button';

export function UlpTeaching({ lesson, onBack }: {
  lesson: TeachingMarker;
  onBack: () => void;
}) {
  return <header className="flex items-center gap-1 border-b px-3 py-2">
    <Button size="sm" variant="ghost" onClick={onBack}><ArrowLeft />知识图谱</Button>
    <span className="min-w-24 flex-1 truncate px-2 text-sm font-medium" title={lesson.title}>
      {lesson.title}{lesson.transfer_title && ' → ' + lesson.transfer_title}
    </span>
  </header>;
}
