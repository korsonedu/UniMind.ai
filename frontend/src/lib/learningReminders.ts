import { spaceStorageKey } from '@/lib/activeWorkspace';

const SETTINGS_KEY = spaceStorageKey('learning-reminder-settings');

export interface LearningReminderSettings {
  testResult: boolean;
}

const DEFAULT_SETTINGS: LearningReminderSettings = {
  testResult: true,
};

const readSettings = (): LearningReminderSettings => {
  if (typeof window === 'undefined') return DEFAULT_SETTINGS;
  try {
    const raw = window.localStorage.getItem(SETTINGS_KEY);
    if (!raw) return DEFAULT_SETTINGS;
    const parsed = JSON.parse(raw) as Partial<LearningReminderSettings>;
    return {
      testResult: parsed.testResult ?? true,
    };
  } catch {
    return DEFAULT_SETTINGS;
  }
};

const writeSettings = (settings: LearningReminderSettings) => {
  if (typeof window === 'undefined') return;
  window.localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
};

export const getLearningReminderSettings = () => readSettings();

export const updateLearningReminderSetting = (
  key: keyof LearningReminderSettings,
  enabled: boolean
) => {
  const next = { ...readSettings(), [key]: enabled };
  writeSettings(next);
  return next;
};

export const isLearningReminderEnabled = (key: keyof LearningReminderSettings) => {
  return readSettings()[key];
};
