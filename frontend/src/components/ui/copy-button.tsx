import { useEffect, useState, type ReactNode } from 'react';
import { toast } from 'sonner';
import { t } from '@/i18n';
import { MorphButton, type MorphButtonStatus } from './morph-button';

export function CopyButton({ text, label, failureMessage, className, iconLabel }: {
  text: string; label: ReactNode; failureMessage: string; className?: string; iconLabel?: string;
}) {
  const [status, setStatus] = useState<MorphButtonStatus>('idle');
  useEffect(() => {
    if (status !== 'success') return;
    const timer = window.setTimeout(() => setStatus('idle'), 1300);
    return () => window.clearTimeout(timer);
  }, [status]);

  return <>
    <MorphButton type="button" variant={iconLabel ? 'ghost' : 'outline'} className={className} disabled={!text} status={status}
      title={iconLabel} aria-label={iconLabel} idleLabel={label} loadingLabel={iconLabel ? null : t('正在复制…')}
      successLabel={iconLabel ? null : t('已复制')} errorLabel={iconLabel ? null : t('重试')}
      onClick={async () => {
        if (status === 'success') return;
        setStatus('loading');
        try {
          await navigator.clipboard.writeText(text);
          setStatus('success');
        } catch {
          setStatus('error');
          toast.error(failureMessage);
        }
      }} />
    <span className="sr-only" role="status">{status === 'success' ? t('已复制') : ''}</span>
  </>;
}
