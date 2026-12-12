import { useState } from 'react';
import { InlineTerms } from './InlineTerms';
import { StageSubmitButton } from './StageSubmitButton';
import { NodeEdgeCanvas } from './canvases/NodeEdgeCanvas';
import type { ScenarioDuelScript, StageProps } from './types';
import './ScenarioDuelStage.css';

type Reveal = ScenarioDuelScript['reveal'];

export function ProgressiveCompare({ compare_rows: rows, left_title: left, right_title: right, revealFirst = true }: Reveal & { revealFirst?: boolean }) {
  const [revealed, setRevealed] = useState(() => new Set<number>(revealFirst ? [0] : []));
  return (
    <div className="stage-duel-compare" aria-label="机制对比">
      <div className="stage-duel-compare-head">
        <span>点击维度核对</span><span>{left}</span><span>{right}</span>
      </div>
      {rows.map((row, index) => (
        <button key={row.dim} type="button" className="stage-duel-compare-row" aria-expanded={revealed.has(index)}
          onClick={() => setRevealed(previous => new Set([...previous, index]))}>
          <strong>{row.dim}</strong>
          {revealed.has(index) ? <><span>{row.left}</span><span>{row.right}</span></> :
            <><span className="stage-duel-mask">点击揭晓</span><span className="stage-duel-mask">点击揭晓</span></>}
        </button>
      ))}
    </div>
  );
}

export function ScenarioDuelStage({
  stage, stageNumber, initialResult, duelDraft, nextStageKind, onStageComplete, onMisconceptionHit, onAsk, onDuelDraftChange,
}: StageProps<ScenarioDuelScript>) {
  const previous = initialResult?.kind === 'scenario_duel' ? initialResult : undefined;
  const [predictionId, setPrediction] = useState(previous?.predictionId ?? duelDraft?.predictionId);
  const [reasonId, setReason] = useState(previous?.reasonId ?? duelDraft?.reasonId);
  const [expanded, setExpanded] = useState(false);
  const prediction = stage.options.find(option => option.id === predictionId);
  const reason = stage.reason_gate.options.find(option => option.id === reasonId);
  const canvas = stage.canvas_data;

  function pickReason(option: ScenarioDuelScript['reason_gate']['options'][number]) {
    if (!prediction || reasonId) return;
    setReason(option.id);
    onDuelDraftChange?.({ predictionId: prediction.id, reasonId: option.id });
    if (!option.is_correct) {
      onMisconceptionHit({
        id: option.id, title: option.misconception_tag || '追问易错点', detail: stage.reveal.summary,
      });
    }
  }

  const interaction = <>
      <div className={canvas ? 'stage-duel-layout' : undefined}>
        {canvas && <NodeEdgeCanvas {...canvas} ariaLabel={stage.prompt}
          warningIds={prediction ? stage.reveal_highlight_ids : undefined} />}
        <div className="stage-duel-options">
        {stage.options.map((option, index) => {
          const feedback = !prediction ? '' : option.is_optimal ? 'right' : prediction.id === option.id ? 'wrong' : 'dimmed';
          return (
            <button key={option.id} type="button" className="stage-duel-option" data-feedback={feedback}
              aria-pressed={predictionId === option.id} disabled={!!prediction} onClick={() => {
                setPrediction(option.id);
                onDuelDraftChange?.({ predictionId: option.id });
              }}>
              <span className={canvas ? 'stage-duel-key' : 'stage-duel-icon'} aria-hidden="true">
                {canvas ? String.fromCharCode(65 + index) : option.icon}
              </span>
              <span className="stage-duel-option-copy">
                <strong>{option.title}</strong>
                <span className="stage-duel-description">{option.desc}</span>
              </span>
            </button>
          );
        })}
        </div>
      </div>
      {prediction && (
        <section className="stage-reason stage-duel-gate" aria-label="防蒙对追问">
          <h3 className="stage-reason-question">⚡ 再追问 1 秒：{stage.reason_gate.question}</h3>
          <div className="stage-reason-options">
            {stage.reason_gate.options.map((option, index) => (
              <button key={option.id} type="button" disabled={!!reason} aria-pressed={reasonId === option.id}
                className={`stage-reason-option${reason ? option.is_correct ? ' right' : reason.id === option.id ? ' wrong' : '' : ''}`}
                onClick={() => pickReason(option)}>
                <span className="stage-option-key">{String.fromCharCode(65 + index)}.</span><span>{option.label}</span>
              </button>
            ))}
          </div>
        </section>
      )}
      {prediction && reason && (
        <div className="stage-duel-reveal">
          <div className={`stage-insight${prediction.is_optimal && reason.is_correct ? '' : ' mirror-hit'}`}>
            <p className="stage-insight-tag">{prediction.is_optimal && reason.is_correct
              ? '✅ 两连精准命中 · 本质机制已解锁'
              : reason.is_correct ? '💡 第一选择踩了坑，追问抓住了原因' : '🎯 找到一个易错点 · 看看它是怎么发生的'}</p>
            <p className="stage-insight-text"><InlineTerms text={stage.reveal.summary} terms={stage.reveal.inline_terms} /></p>
          </div>
          <ProgressiveCompare {...stage.reveal} revealFirst={!canvas} />
          {stage.reveal.folded_narration && (
            <>
              <button type="button" className="stage-duel-fold" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
                📖 {expanded ? '收起完整口播举例 ▴' : '展开完整口播举例 ▾'}
              </button>
              {expanded && <p className="stage-duel-narration">{stage.reveal.folded_narration}</p>}
            </>
          )}
        </div>
      )}
    </>;

  return (
    <section className="stage-scene">
      <p className="stage-kicker"><span className="stage-kicker-pill">第 {stageNumber} 幕 · 先押注再揭晓</span>别翻书，3 秒凭直觉选</p>
      <h2 className="stage-headline stage-duel-headline">{stage.prompt}</h2>
      {(stage.subtitle || stage.inline_terms?.length) && <p className="stage-lead">
        <InlineTerms text={stage.subtitle} terms={stage.inline_terms} showUnmatched />
      </p>}
      {canvas ? <div className="stage-duel-panel">{interaction}</div> : interaction}
      {prediction && reason && (
          <div className={canvas ? 'stage-action-dock stage-duel-actions' : 'stage-action-dock'}>
            <StageSubmitButton className={canvas ? 'stage-primary' : 'stage-primary accent'} onClick={() => onStageComplete({
              kind: 'scenario_duel',
              predictionId: prediction.id, predictionLabel: prediction.title, predictionOptimal: prediction.is_optimal,
              reasonId: reason.id, reasonLabel: reason.label, reasonCorrect: reason.is_correct,
            })}>
              {nextStageKind === 'balance_sim' && !canvas ? `进入第 ${stageNumber + 1} 幕 · 亲手拨动比价天平 →` : '继续下一幕 →'}
            </StageSubmitButton>
            {onAsk && <button type="button" className="stage-ghost"
              onClick={() => onAsk('用现代生活里的例子把这幕的机制再讲一遍。')}>有点晕，换个现代例子</button>}
          </div>
      )}
    </section>
  );
}
