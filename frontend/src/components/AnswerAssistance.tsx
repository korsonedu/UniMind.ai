import { t } from '@/i18n';

export function AnswerAssistance({ value, disabled, onChange }: {
  value: string; disabled?: boolean; onChange: (value: string) => void;
}) {
  return <label className="um-inline-practice-assistance inline-flex items-center gap-2 text-sm text-muted-foreground">
    {t('作答方式')}
    <select aria-label={t('本次作答帮助程度')} disabled={disabled} value={value} className="rounded-lg border bg-background px-2 py-1 text-foreground"
      onChange={event => onChange(event.target.value)}>
      <option value="unknown">{t('尚未说明')}</option>
      <option value="independent">{t('独立作答')}</option>
      <option value="hint">{t('获得提示')}</option>
      <option value="guided">{t('逐步引导完成')}</option>
    </select>
  </label>;
}
