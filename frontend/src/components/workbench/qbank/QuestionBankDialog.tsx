import type { ReactNode } from 'react';
import * as AlertDialog from '@radix-ui/react-alert-dialog';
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

export function QuestionBankConfirm({ title, description, action, onConfirm, children, onCancel }: {
  title: string;
  description: string;
  action: string;
  onConfirm: () => void;
  children?: ReactNode;
  onCancel?: () => void;
}) {
  return <AlertDialog.Root open={children ? undefined : true} onOpenChange={open => { if (!open) onCancel?.(); }}>
    {children && <AlertDialog.Trigger asChild>{children}</AlertDialog.Trigger>}
    <AlertDialog.Portal>
      <AlertDialog.Overlay className="qbank-overlay qbank-confirm-overlay" />
      <AlertDialog.Content className="um-native-agent qbank-dialog qbank-confirm">
        <AlertDialog.Title>{title}</AlertDialog.Title>
        <AlertDialog.Description className="um-wb-muted">{description}</AlertDialog.Description>
        <footer className="qbank-dialog-actions">
          <AlertDialog.Cancel className="um-agent-button">{t('取消')}</AlertDialog.Cancel>
          <AlertDialog.Action className="um-agent-button um-agent-button-primary" onClick={onConfirm}>{action}</AlertDialog.Action>
        </footer>
      </AlertDialog.Content>
    </AlertDialog.Portal>
  </AlertDialog.Root>;
}
