import { t } from '@/i18n';
import { InlineUndoBar } from './inline-undo-bar';
import { DELETE_UNDO_MS, type DeleteState } from './use-deferred-delete';

export function DeferredDelete({ state, onUndo }: { state: DeleteState; onUndo: () => void }) {
  return state.committing
    ? <span className="um-wb-muted" role="status">{t('删除中…')}</span>
    : <InlineUndoBar message={t('可撤销删除「{0}」', { 0: state.label })} undoLabel={t('撤销')}
      durationMs={DELETE_UNDO_MS} onUndo={onUndo} />;
}
