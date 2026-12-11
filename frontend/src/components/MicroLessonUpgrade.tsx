import { t } from '@/i18n';

export function MicroLessonUpgrade({ reason, pending, failed, errorMessage, onUpgrade }: {
  reason?: string;
  pending: boolean;
  failed?: boolean;
  errorMessage?: string;
  onUpgrade: () => void;
}) {
  const showError = failed && !pending;
  return <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-muted/50 px-3 py-2 text-sm">
    <span role={showError ? 'alert' : 'status'}>{t(showError ? errorMessage || '暂时无法更新微课，请重试。'
      : pending && !reason ? '更新期间可以继续学习当前微课。'
      : reason === 'new_source_aligned' ? '新讲义已对齐' : '有新版微课')}</span>
    <button type="button" className="font-medium text-primary underline underline-offset-2 disabled:opacity-50"
      disabled={pending} onClick={onUpgrade}>{t(pending ? '正在更新…' : '更新微课')}</button>
  </div>;
}
