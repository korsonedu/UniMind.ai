import { getLocale } from '@/i18n';
export interface AIUsage {
  used: number;
  limit: number | null;
  remaining: number | null;
  base_remaining: number | null;
  addon_remaining: number;
  resets_at: string;
  configured: boolean;
  unlimited: boolean;
}

export interface LearningAccess {
  is_course_student: boolean;
  instance_compute_source?: 'local_codex';
  referral_membership_expires_at?: string | null;
  cohort: { id: number; name: string; target_year: number; exam_date: string | null;
    starts_on: string; ends_on: string; state: string; service_active: boolean } | null;
  ai_usage: AIUsage;
  addons: { id: number; name: string; ai_calls: number; used_calls: number; pending?: number; expires_at: string }[];
}

export const learningPrice = (cents: number) => new Intl.NumberFormat(getLocale(), { style: 'currency', currency: 'CNY' }).format(cents / 100);
export const learningDate = (value: string) => new Intl.DateTimeFormat(getLocale(), { dateStyle: 'medium', ...(/^\d{4}-\d{2}-\d{2}$/.test(value) ? { timeZone: 'UTC' } : {}) }).format(new Date(value));
export const learningReset = (value: string) => new Intl.DateTimeFormat(getLocale(), { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value));
