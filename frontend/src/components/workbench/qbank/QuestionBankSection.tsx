import { useState } from 'react';
import { ArrowUpRight, Exam, PencilSimple, Trash } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { t } from '@/i18n';
import { normalizeApiError } from '@/lib/apiError';
import { useWorkbenchQuestionBanks } from '@/lib/workbenchQuestionBankApi';
import type { ProjectQuestionBankSummary } from '@/types/workbench';
import { QuestionBankExport, QuestionBankProgress } from './QuestionBankControls';
import { QuestionBankConfirm, QuestionBankDialog } from './QuestionBankDialog';

function RenameDialog({ bank, busy, error, onSave, onClose }: {
  bank: ProjectQuestionBankSummary;
  busy: boolean;
  error?: string;
  onSave: (title: string) => void;
  onClose: () => void;
}) {
  const [title, setTitle] = useState(bank.title);
  return <QuestionBankDialog title={t('重命名题库')} busy={busy} onClose={onClose}>
    <form className="qbank-form" onSubmit={event => {
      event.preventDefault();
      if (!busy && title.trim()) onSave(title.trim());
    }}>
      <label className="qbank-field">{t('题库名称')}<input className="um-wb-studio-input" value={title} maxLength={240} required
        disabled={busy} onChange={event => setTitle(event.target.value)} /></label>
      {error && <p className="um-wb-error" role="alert">{error}</p>}
      <footer className="qbank-dialog-actions">
        <button type="button" className="um-agent-button" disabled={busy} onClick={onClose}>{t('取消')}</button>
        <button type="submit" className="um-agent-button um-agent-button-primary" disabled={busy || !title.trim() || title.trim() === bank.title}>
          {t('保存修改')}
        </button>
      </footer>
    </form>
  </QuestionBankDialog>;
}

export function QuestionBankSection({ projectId, banks, onOpen }: {
  projectId: number;
  banks: ReturnType<typeof useWorkbenchQuestionBanks>;
  onOpen: (bank: ProjectQuestionBankSummary, opener: HTMLElement) => void;
}) {
  const [rename, setRename] = useState<ProjectQuestionBankSummary>();
  const [renameError, setRenameError] = useState<string>();
  const busy = banks.patch.isPending || banks.remove.isPending;
  const reportError = (cause: unknown, message: string) => toast.error(normalizeApiError(cause, t(message)).message);

  return <section className="um-wb-studio-section">
    <h3>{t('电子题库')}</h3>
    {banks.list.isPending && <p role="status" className="um-wb-muted">{t('正在读取电子题库…')}</p>}
    {banks.list.isError && <button type="button" className="um-agent-button" onClick={() => void banks.list.refetch()}>{t('题库列表读取失败，重试')}</button>}
    {banks.list.data?.length === 0 && <p className="um-wb-muted">{t('暂无电子题库')}</p>}
    {banks.list.data && banks.list.data.length > 0 && <ul className="qbank-list">
      {banks.list.data.map(bank => <li key={bank.id}>
        <button className="qbank-list-title" type="button" onClick={event => onOpen(bank, event.currentTarget)}>
          <Exam size={17} /><span>{bank.title}</span><ArrowUpRight size={14} />
        </button>
        <QuestionBankProgress bank={bank} />
        {bank.error_message && (bank.status === 'failed' || bank.status === 'partial') && <p className="um-wb-error qbank-list-error">{bank.error_message}</p>}
        <div className="qbank-actions">
          {bank.question_count > 0 && <button className="um-agent-button" type="button"
            onClick={event => onOpen(bank, event.currentTarget)}>{t('开始刷题')}</button>}
          {(bank.status === 'failed' || bank.status === 'partial') && <button className="um-agent-button" type="button" disabled={busy}
            onClick={() => banks.patch.mutate({ id: bank.id, body: { action: 'retry' } }, {
              onError: cause => reportError(cause, '重试失败，请稍后再试。'),
            })}>{t('重试')}</button>}
          <button type="button" className="um-agent-icon-button" disabled={busy} aria-label={t('重命名')} title={t('重命名')} onClick={() => {
            setRename(bank);
            setRenameError(undefined);
          }}><PencilSimple size={17} /></button>
          <QuestionBankExport projectId={projectId} bank={bank} />
          <QuestionBankConfirm title={t('删除这份电子题库？')} description={bank.title} action={t('删除')}
            onConfirm={() => banks.remove.mutate(bank.id, { onError: cause => reportError(cause, '删除失败，请重试。') })}>
            <button className="um-agent-icon-button" type="button" disabled={busy} aria-label={t('删除')} title={t('删除')}><Trash size={17} /></button>
          </QuestionBankConfirm>
        </div>
      </li>)}
    </ul>}
    {rename && <RenameDialog bank={rename} busy={busy} error={renameError} onClose={() => setRename(undefined)}
      onSave={title => {
        setRenameError(undefined);
        banks.patch.mutate({ id: rename.id, body: { title } }, {
          onSuccess: () => setRename(undefined),
          onError: cause => setRenameError(normalizeApiError(cause, t('名称未保存，请重试。')).message),
        });
      }} />}
  </section>;
}
