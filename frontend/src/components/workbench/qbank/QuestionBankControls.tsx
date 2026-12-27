import { useState } from 'react';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { DownloadSimple } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { Progress } from '@/components/ui/progress';
import { t } from '@/i18n';
import { normalizeApiError } from '@/lib/apiError';
import { downloadQuestionBank, isQuestionBankProcessing } from '@/lib/workbenchQuestionBankApi';
import type { ProjectQuestionBankSummary } from '@/types/workbench';
import { accuracyPercent } from './questionBankPractice';

export function QuestionBankProgress({ bank }: { bank: ProjectQuestionBankSummary }) {
  const parsing = isQuestionBankProcessing(bank);
  const partial = bank.status === 'partial';
  const status = parsing ? t('解析中 {0}/{1}', { 0: bank.processed_units, 1: bank.total_units })
    : partial ? t('部分完成 · {0}/{1}', { 0: bank.processed_units, 1: bank.total_units })
    : bank.status === 'failed' ? t('失败')
    : bank.correct_count + bank.wrong_count === 0 ? t('{0} 题', { 0: bank.question_count })
    : t('{0} 题 · 正确率 {1}%', { 0: bank.question_count, 1: accuracyPercent(bank.correct_count, bank.correct_count + bank.wrong_count) });

  return <div className="qbank-progress" role="status">
    <span className="qbank-badge" data-tone={bank.status === 'failed' ? 'wrong' : partial ? 'warning' : undefined}>{status}</span>
    {(parsing || partial) && <Progress className="qbank-progress-track" aria-label={t('题库解析进度')} max={bank.total_units || 1}
      value={bank.total_units > 0 ? bank.processed_units : undefined} />}
  </div>;
}

export function QuestionBankExport({ projectId, bank }: { projectId: number; bank: ProjectQuestionBankSummary }) {
  const [busy, setBusy] = useState(false);
  const download = async (format: 'json' | 'markdown') => {
    setBusy(true);
    try {
      await downloadQuestionBank(projectId, bank, format);
    } catch (cause) {
      toast.error(normalizeApiError(cause, t('导出失败，请重试。')).message);
    } finally {
      setBusy(false);
    }
  };
  return <DropdownMenu.Root>
    <DropdownMenu.Trigger asChild>
      <button type="button" className="um-agent-button" disabled={busy}>
        <DownloadSimple size={16} />{t(busy ? '正在导出…' : '导出')}
      </button>
    </DropdownMenu.Trigger>
    <DropdownMenu.Portal>
      <DropdownMenu.Content className="qbank-menu" align="end" sideOffset={6}>
        <DropdownMenu.Item onSelect={() => void download('json')}>{t('导出 JSON（标准题库格式）')}</DropdownMenu.Item>
        <DropdownMenu.Item onSelect={() => void download('markdown')}>{t('导出 Markdown')}</DropdownMenu.Item>
      </DropdownMenu.Content>
    </DropdownMenu.Portal>
  </DropdownMenu.Root>;
}
