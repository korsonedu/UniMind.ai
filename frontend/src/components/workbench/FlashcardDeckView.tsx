import { flushSync } from 'react-dom';
import { Fragment, useRef, useState } from 'react';
import { usePhoneUi } from '@/lib/phoneUi';
import { ArrowLeft, ArrowRight, ArrowsClockwise } from '@phosphor-icons/react';
import { OdometerNumber } from '@/components/ui/odometer-number';
import { t } from '@/i18n';
import { MOTION_SPRING, prefersReducedMotion } from '@/lib/motion';
import type { FlashcardMastery, StudioFlashcard, WorkbenchCitation } from '@/types/workbench';
import { CitationPill } from './CitationPill';
import { flashcardStep } from './studioPractice';
import type { WorkbenchCitationContextValue } from './workbenchCitations';

type Rating = Exclude<FlashcardMastery, 'unseen'>;

export function FlashcardDeckView({ cards, citations, onRate, saving, ...citationContext }: WorkbenchCitationContextValue & {
  cards: StudioFlashcard[];
  citations: WorkbenchCitation[];
  onRate: (cardId: string, rating: Rating) => void;
  saving: boolean;
}) {
  const [index, setIndex] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const flipButton = useRef<HTMLButtonElement>(null);
  const cardSurface = useRef<HTMLDivElement>(null);
  const slide = useRef<Animation>(undefined);
  const card = cards[index];
  const phone = usePhoneUi();
  const citation = citations.find(row => row.cite_key === card.cite_key);
  const mastered = cards.filter(row => row.mastery === 'mastered').length;
  const [masteredPrefix, masteredSuffix] = t('已掌握 {0} 张').split('{0}');
  const move = (key: string) => {
    const next = flashcardStep(index, key, cards.length);
    if (next !== index) {
      const showCard = () => {
        setFlipped(false);
        setIndex(next);
      };
      const surface = cardSurface.current;
      if (phone && surface && document.startViewTransition && !prefersReducedMotion()) {
        surface.style.viewTransitionName = next > index ? 'um-next-card' : 'um-prev-card';
        const transition = document.startViewTransition(() => flushSync(showCard));
        void transition.finished.finally(() => { surface.style.viewTransitionName = ''; });
        return;
      }
      showCard();
      if (!prefersReducedMotion()) {
        slide.current?.cancel();
        slide.current = cardSurface.current?.animate?.([
          { transform: `translateX(${next > index ? 14 : -14}px)`, opacity: .55 },
          { transform: 'translateX(0)', opacity: 1 },
        ], { duration: 240, easing: MOTION_SPRING });
      }
    }
  };

  return <section className="um-wb-deck" aria-label={t('闪卡组')} onKeyDown={event => {
    if (event.altKey || event.ctrlKey || event.metaKey || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    move(event.key);
  }}>
    <div className="um-wb-deck-counts" aria-live="polite">
      <span>{t('第 {0} 张，共 {1} 张', { 0: index + 1, 1: cards.length })}</span>
      <span className="sr-only">{t('已掌握 {0} 张', { 0: mastered })}</span>
      <span aria-hidden="true">{masteredPrefix}<OdometerNumber value={mastered} />{masteredSuffix}</span>
    </div>
    <progress className="um-wb-studio-progress" value={index + 1} max={cards.length} aria-label={t('闪卡进度')} />
    <div ref={cardSurface} className="um-wb-flashcard" data-flipped={flipped}>
      <Fragment key={phone ? card.id : undefined}>
        <button type="button" className="um-wb-card-face um-wb-card-front" aria-label={`${card.front} · ${t('查看答案')}`}
          aria-hidden={flipped || undefined} inert={flipped} onClick={() => { setFlipped(true); flipButton.current?.focus(); }}>
          <small>{phone ? t('问题') : t('正面 · 问题')}</small>
          <strong>{card.front}</strong>
          {card.hint && <span>{t('提示：{0}', { 0: card.hint })}</span>}
        </button>
        <div className="um-wb-card-face um-wb-card-back" aria-hidden={!flipped || undefined} inert={!flipped}>
          <small>{phone ? t('答案') : t('背面 · 答案')}</small>
          <p>{card.back}</p>
          {citation && <CitationPill citation={citation} {...citationContext} />}
        </div>
      </Fragment>
    </div>
    <div className="um-wb-studio-tools">
      <button type="button" className="um-agent-button" ref={flipButton} aria-pressed={flipped} onClick={() => setFlipped(!flipped)}>
        <ArrowsClockwise size={15} />{flipped ? t('查看问题') : t('查看答案')}
      </button>
      <button type="button" className="um-agent-button" disabled={saving || !flipped} aria-pressed={card.mastery === 'learning'}
        onClick={() => onRate(card.id, 'learning')}>{t('待加强')}</button>
      <button type="button" className="um-agent-button" disabled={saving || !flipped} aria-pressed={card.mastery === 'mastered'}
        onClick={() => onRate(card.id, 'mastered')}>{t('已掌握')}</button>
    </div>
    <div className="um-wb-deck-controls">
      <button type="button" className="um-agent-button" disabled={index === 0} onClick={() => move('ArrowLeft')}><ArrowLeft size={15} />{t('上一张')}</button>
      <button type="button" className="um-agent-button" disabled={index === cards.length - 1} onClick={() => move('ArrowRight')}>{t('下一张')}<ArrowRight size={15} /></button>
    </div>
  </section>;
}
