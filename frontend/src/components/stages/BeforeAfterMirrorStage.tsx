import type { ReactNode } from 'react';
import { t } from '@/i18n';
import type { StageResult } from './types';
import type { StageSignalsResponse } from '@/lib/stageSignals';
import './BeforeAfterMirrorStage.css';

type Props = {
  results: readonly StageResult[];
  blockCode: string;
  reviewDueAt?: string | null;
  reviewStatus?: StageSignalsResponse['review_status'];
  continuesToNextStep?: boolean;
  interest?: boolean;
  isSaving?: boolean;
  saveFailed?: boolean;
  onFinish: () => void;
  onBack?: () => void;
  onOpenAssessment?: () => void;
  expression?: ReactNode;
};

export function BeforeAfterMirrorStage({
  results, blockCode, interest, reviewDueAt, reviewStatus, continuesToNextStep, isSaving, saveFailed, onFinish, onBack, onOpenAssessment, expression,
}: Props) {
  const prediction = results.find(result => result.kind === 'scenario_duel');
  const verified = results.filter(result => result.kind === 'spot_the_trap' || result.kind === 'asset_sort');
  const reviewScheduled = Boolean(reviewDueAt);
  const mastered = reviewStatus === 'mastered';
  const dueLabel = reviewDueAt && new Date(reviewDueAt).toLocaleString();

  return (
    <section className="stage-scene">
      <p className="stage-kicker">
        <span className="stage-kicker-pill stage-mirror-kicker">
          {mastered ? '🏆 长期掌握' : reviewScheduled ? (continuesToNextStep ? '🏆 本课初通完成' : '🏆 本块初通完成') : '认知对照'}
        </span>
        学习前 vs 现在
      </p>
      <h2 className="stage-headline">{interest ? t('看完这一幕，你的想法变了吗？') : '从第一直觉，到亲手完成检验'}</h2>
      <div className="stage-mirror-grid">
        <div className="stage-mirror-column">
          <h3>学习前 · 你的第一直觉</h3>
          {prediction ? (
            <div className="stage-mirror-text">
              <p>你先选了「{prediction.predictionLabel}」。</p>
              <p>在追问时，你选了「{prediction.reasonLabel}」（{prediction.reasonCorrect ? '答对' : '答错'}）。</p>
            </div>
          ) : <p className="stage-mirror-text">本次没有可回显的首幕预测。</p>}
        </div>
        <div className="stage-mirror-column after">
          <h3>{interest ? t('现在 · 你发现了什么') : '现在 · 已验证的真实能力'}</h3>
          {verified.length ? <ul className="stage-mirror-text">
            {verified.flatMap((result, index) => result.kind === 'spot_the_trap' ? [
              <li key={`transfer-${index}`}>✅ 成功完成换壳迁移，选出「{result.transferAnswerLabel}」。</li>,
              <li key={`trap-${index}`}>✅ 亲手揪出错误说法「{result.caughtSegmentText}」。</li>,
            ] : [<li key={`sort-${index}`}>✅ 正确归类了 {Object.keys(result.placements).length} 项资产。</li>])}
          </ul> : <p className="stage-mirror-text">{interest ? t('想想哪个细节最让你意外。') : '可以通过本块检测继续验证掌握情况。'}</p>}
        </div>
      </div>
      {mastered && <div className="stage-insight"><p className="stage-insight-tag">FSRS 闭卷复习已通过</p></div>}
      {reviewScheduled && !mastered && (
        <div className="stage-insight indigo">
          <p className="stage-insight-tag">⏳ 初通完成 · FSRS 闭卷回血</p>
          <p className="stage-insight-text stage-mirror-review">
            首次闭卷回血在初通 72 小时后。<strong>{blockCode}</strong> 当前复习时间为 {dueLabel}。
            到期答对后，图谱会标记为长期掌握。
          </p>
        </div>
      )}
      <div className="stage-action-dock">
        <button type="button" className="stage-primary emerald" disabled={isSaving || saveFailed} onClick={onOpenAssessment ?? onFinish}>
          {t(isSaving ? '正在保存学习记录…' : interest ? continuesToNextStep ? '继续探索 →' : '查看本块小结 →'
            : onOpenAssessment ? '开始本块通关检测' : continuesToNextStep ? '继续学习下一步 →' : '返回知识图谱 →')}
        </button>
        {expression}
        {onOpenAssessment && onBack && <button type="button" className="stage-ghost" disabled={isSaving} onClick={onBack}>
          {t('返回知识图谱 →')}
        </button>}
      </div>
    </section>
  );
}
