import type { ReactNode } from 'react';
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger } from '@/components/ui/alert-dialog';
import * as Dialog from '@radix-ui/react-dialog';
import { X } from '@phosphor-icons/react';
import { t } from '@/i18n';

export function QuestionBankDialog({ title, description, busy, onClose, children }: {
  title: string;
  description?: string;
  busy: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  return <Dialog.Root open onOpenChange={open => { if (!open && !busy) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="qbank-overlay qbank-nested-overlay" />
      <Dialog.Content className="um-native-agent qbank-dialog" {...(!description && { 'aria-describedby': undefined })}>
        <header className="qbank-dialog-heading">
          <Dialog.Title>{title}</Dialog.Title>
          <Dialog.Close asChild><button type="button" className="um-agent-icon-button" aria-label={t('关闭')} disabled={busy}><X size={19} /></button></Dialog.Close>
        </header>
        {description && <Dialog.Description className="um-wb-muted">{description}</Dialog.Description>}
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

export function QuestionBankConfirm({ title, description, action, onConfirm, children, onCancel, destructive }: {
  title: string;
  description: string;
  action: string;
  onConfirm: () => void;
  children?: ReactNode;
  onCancel?: () => void;
  destructive?: boolean;
}) {
  return <AlertDialog open={children ? undefined : true} onOpenChange={open => { if (!open) onCancel?.(); }}>
    {children && <AlertDialogTrigger asChild>{children}</AlertDialogTrigger>}
    <AlertDialogContent>
      <AlertDialogHeader>
        <AlertDialogTitle>{title}</AlertDialogTitle>
        <AlertDialogDescription>{description}</AlertDialogDescription>
      </AlertDialogHeader>
      <AlertDialogFooter>
        <AlertDialogCancel>{t('取消')}</AlertDialogCancel>
        <AlertDialogAction variant={destructive ? 'destructive' : 'default'} onClick={onConfirm}>{action}</AlertDialogAction>
      </AlertDialogFooter>
    </AlertDialogContent>
  </AlertDialog>;
}
