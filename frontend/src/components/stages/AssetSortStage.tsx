import { useState } from 'react';
import { InlineTerms } from './InlineTerms';
import { StageSubmitButton } from './StageSubmitButton';
import type { AssetSortResult, AssetSortScript, StageProps } from './types';
import './AssetSortStage.css';

export function AssetSortStage({ stage, initialResult, nextStageKind, onStageComplete }: StageProps<AssetSortScript>) {
  const previous = initialResult?.kind === 'asset_sort' ? initialResult : undefined;
  const [selected, setSelected] = useState<string>();
  const [placements, setPlacements] = useState<Record<string, string>>(() => previous?.placements ?? {});
  const [firstPlacement, setFirstPlacement] = useState<AssetSortResult['firstPlacement']>(previous?.firstPlacement);
  const [message, setMessage] = useState<{ text: string; correct: boolean }>();
  const allPlaced = stage.items.every(item => placements[item.id] === item.target_bucket_id);
  const moneyLevels = stage.buckets.map(bucket => bucket.id).join('/') === 'm0/m1/m2';

  function place(bucket: AssetSortScript['buckets'][number]) {
    const item = stage.items.find(asset => asset.id === selected);
    if (!item || Object.hasOwn(placements, item.id)) return;
    const correct = item.target_bucket_id === bucket.id;
    setFirstPlacement(first => first ?? {
      itemId: item.id, itemLabel: item.label, bucketId: bucket.id, bucketTitle: bucket.title, correct,
    });
    if (!correct) {
      setMessage({ correct, text: item.wrong_hint });
      return;
    }
    const next = { ...placements, [item.id]: bucket.id };
    setPlacements(next);
    setSelected(undefined);
    const finished = stage.items.every(asset => next[asset.id] === asset.target_bucket_id);
    const completion = moneyLevels
      ? '全部归类正确！M0 流动性最强，M1 反映现实购买力，M2 反映潜在购买力。'
      : '全部归类正确！';
    setMessage({ correct, text: finished ? completion : '放对了！继续点选下一个资产。' });
  }

  return (
    <section className="stage-scene">
      <p className="stage-kicker">
        <span className="stage-kicker-pill">{moneyLevels ? '互动归类台 · M0 / M1 / M2' : '互动归类台'}</span>
        {moneyLevels ? '动手按流动性从高到低归类' : '动手归类'}
      </p>
      <h2 className="stage-headline">{stage.prompt}</h2>
      <p className="stage-lead">
        <InlineTerms text={stage.subtitle || '先点选下方项目，再点它所属的分类桶。'} terms={stage.inline_terms} showUnmatched />
      </p>
      <div className="asset-sort-pool" role="group" aria-label="待归类项目">
        {stage.items.map(item => (
          <button key={item.id} type="button" className="asset-sort-chip" aria-pressed={selected === item.id}
            disabled={Object.hasOwn(placements, item.id)} onClick={() => setSelected(item.id)}>
            {item.label}
          </button>
        ))}
      </div>
      <div className="asset-sort-buckets" role="group" aria-label="分类桶">
        {stage.buckets.map(bucket => (
          <button key={bucket.id} type="button" className="asset-sort-bucket" aria-label={bucket.title} onClick={() => place(bucket)}>
            <span className="asset-sort-bucket-title">{bucket.title}</span>
            <span className="asset-sort-bucket-sub">{bucket.sub}</span>
            <span className="asset-sort-items">
              {stage.items.filter(item => placements[item.id] === bucket.id)
                .map(item => <span key={item.id} className="asset-sort-tag">{item.label}</span>)}
            </span>
          </button>
        ))}
      </div>
      {message && <p className="asset-sort-feedback" data-correct={message.correct} role="status">
        {message.correct ? '✅ ' : '❌ '}{message.text}
      </p>}
      <div className="stage-action-dock">
        <StageSubmitButton className="stage-primary emerald" disabled={!allPlaced}
          onClick={() => onStageComplete({ kind: 'asset_sort', placements, firstPlacement })}>
          {nextStageKind ? '完成归类，继续下一幕 →' : '完成归类 →'}
        </StageSubmitButton>
      </div>
    </section>
  );
}
