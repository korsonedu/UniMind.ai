import { t } from '@/i18n';

export function QueuedMessages({ queuedTexts }: { queuedTexts: string[] }) {
  if (!queuedTexts.length) return null;
  return (
    <div role="status" className="mb-1 max-h-20 overflow-y-auto px-2 text-xs leading-5 text-muted-foreground">
      {queuedTexts.map((text, index) => (
        <div key={index} className="truncate" title={text}>{t('等待发送')} · {text}</div>
      ))}
    </div>
  );
}
