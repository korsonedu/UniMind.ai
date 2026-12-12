import type { ReactNode } from 'react';
import { InlineTerms } from './InlineTerms';
import { StageSubmitButton } from './StageSubmitButton';
import type { InlineTerm, StageChoice } from './types';
import './GoldenStages.css';

export function GoldenStage({ stageNumber, label, title, lead, terms, children }: {
  stageNumber: number;
  label: string;
  title: string;
  lead?: string;
  terms?: InlineTerm[];
  children: ReactNode;
}) {
  return (
    <section className="golden-stage">
      <header className="golden-heading">
        <p className="golden-eyebrow">第 {stageNumber} 幕 · {label}</p>
        <h2>{title}</h2>
        {(lead || Boolean(terms?.length)) && (
          <p className="golden-lead"><InlineTerms text={lead ?? ''} terms={terms} showUnmatched /></p>
        )}
      </header>
      {children}
    </section>
  );
}

export function GoldenActions({ onBack, status, localNextLabel, disabled, onNext }: {
  onBack?: () => void;
  status?: string;
  localNextLabel?: string;
  disabled?: boolean;
  onNext: () => void;
}) {
  return (
    <div className="golden-actions">
      {onBack && <button type="button" className="golden-ghost" onClick={onBack}>← 上一幕</button>}
      {status && <span className="golden-caption" aria-live="polite">{status}</span>}
      {localNextLabel ? <button type="button" className="golden-primary" disabled={disabled} onClick={onNext}>{localNextLabel}</button>
        : <StageSubmitButton className="golden-primary" disabled={disabled} onClick={onNext}>继续下一幕 →</StageSubmitButton>}
    </div>
  );
}

export function GoldenChoices({ options, selected, onPick }: {
  options: StageChoice[];
  selected?: StageChoice;
  onPick: (option: StageChoice) => void;
}) {
  return (
    <div className="golden-choice-list">
      {options.map((option, index) => (
        <button type="button" className="golden-choice" key={option.id}
          aria-pressed={selected?.id === option.id} disabled={selected?.is_correct}
          data-feedback={selected?.id === option.id ? option.is_correct ? 'correct' : 'wrong' : undefined}
          onClick={() => onPick(option)}>
          <span className="golden-choice-key" aria-hidden="true">{String.fromCharCode(65 + index)}</span>
          <span>{option.label}</span>
        </button>
      ))}
    </div>
  );
}
