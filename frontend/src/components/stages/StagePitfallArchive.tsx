import * as Dialog from '@radix-ui/react-dialog';
import { t, useLocale } from '@/i18n';
import type { ArchivedStagePitfall } from '@/lib/stageSignals';
import './StagePitfallArchive.css';

export function StagePitfallArchive({ pitfalls }: { pitfalls: readonly ArchivedStagePitfall[] }) {
  useLocale();

  return <Dialog.Root>
    <Dialog.Trigger type="button" className="stage-pitfall-pill" title={t('防坑档案')}>
      <span aria-hidden="true">📌</span>
      <span className="stage-pitfall-pill-label">{t('防坑档案')}</span>
      <span className="stage-pitfall-count" aria-live="polite">{pitfalls.length}</span>
    </Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="stage-pitfall-overlay" />
      <Dialog.Content className="stage-pitfall-drawer">
        <div className="stage-pitfall-drawer-head">
          <Dialog.Title className="stage-pitfall-drawer-title">
            <span aria-hidden="true">📌 </span>{t('自动防坑档案')}
          </Dialog.Title>
          <Dialog.Close type="button" className="stage-pitfall-close" aria-label={t('关闭')}>
            <span aria-hidden="true">✕</span>
          </Dialog.Close>
        </div>
        <Dialog.Description className="stage-pitfall-description">
          {t('推演中遇到的误区和抓到的错误会自动记在这里，方便考前回看。')}
        </Dialog.Description>
        {pitfalls.length ? <ul className="stage-pitfall-list" role="list">
          {pitfalls.map(pitfall => <li className="stage-pitfall-entry" key={pitfall.id}>
            <strong>{pitfall.title}</strong>
            <p>{pitfall.body}</p>
          </li>)}
        </ul> : <p className="stage-pitfall-description">{t('暂无防坑记录。')}</p>}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
