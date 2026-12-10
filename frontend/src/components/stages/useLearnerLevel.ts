import { useState } from 'react';
import { toast } from 'sonner';
import { t } from '@/i18n';
import type { LearnerLevel } from '@/types/knowledgeBuilder';

function readPreference(key: string): LearnerLevel | undefined {
  try {
    const value = window.localStorage.getItem(key);
    if (value === 'novice' || value === 'review') return value;
  } catch {
    // The current session can still change level when storage is unavailable.
  }
}

export function useLearnerLevel(projectId: number, userId: number | undefined, projectDefault: unknown) {
  const key = `unimind:learner-level:${userId ?? 'local'}:${projectId}`;
  const [preference, setPreference] = useState(() => ({ key, value: readPreference(key) }));
  if (preference.key !== key) setPreference({ key, value: readPreference(key) });
  const level = (preference.key === key ? preference.value : undefined) ?? (projectDefault === 'review' ? 'review' : 'novice');

  function selectLevel(next: LearnerLevel, reason?: 'terms' | 'confused') {
    if (next === level) return;
    setPreference({ key, value: next });
    try {
      window.localStorage.setItem(key, next);
    } catch {
      // Keep the in-memory preference for this session.
    }
    const message = reason === 'terms' ? '已切到零基础，补上术语图解和动手练习 🌱'
      : reason === 'confused' ? '已切到零基础，从图解和动手练习开始 🌱'
      : next === 'novice' ? '🌱 零基础 · 从图解和动手练习开始' : '⚡ 有基础 · 直接进入核心辨析';
    toast(t(message), { duration: 2400, className: 'stage-level-toast', unstyled: true });
  }

  return { level, selectLevel };
}
