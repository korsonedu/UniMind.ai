import { useState } from "react";
import { NodeEdgeCanvas } from "./canvases/NodeEdgeCanvas";
import { GoldenActions, GoldenStage } from "./GoldenStage";
import { StageSubmitButton } from "./StageSubmitButton";
import type { BalanceSimScript, DiscreteBalanceSimScript, FormulaBalanceSimScript, StageProps } from "./types";
import "./BalanceSimStage.css";

const formatNumber = new Intl.NumberFormat("en-US", {
  useGrouping: false,
  maximumSignificantDigits: 10,
});
const formatPercent = new Intl.NumberFormat("en-US", {
  useGrouping: false,
  maximumFractionDigits: 1,
});

const SIMULATION_LABELS = {
  gresham_ratio: {
    diagram: "格雷欣法则动态天平",
    left: "🪙 金币",
    right: "⚪ 银币",
    metrics: ["套利方向（谁被藏进抽屉？）", "挤满市场的「劣币」", "每花 1 枚良币的白亏成本"],
    explanation: "偏离率等于官价与市价之差的绝对值除以较低的比价。",
  },
  linear_tradeoff: {
    diagram: "线性取舍动态天平",
    left: "起始值",
    right: "边际变化",
    metrics: ["起始条件", "变化方向", "线性结果"],
    explanation: "结果等于截距加上斜率与输入值的乘积。",
  },
  multiplier_flow: {
    diagram: "货币乘数动态天平",
    left: "准备金",
    right: "现金漏损",
    metrics: ["资金留存", "资金流向", "货币乘数"],
    explanation: "货币乘数等于一加现金比率，除以准备金率、超额准备金率和现金比率之和。",
  },
};

function calculateScenario(stage: FormulaBalanceSimScript, index: number): {
  angle: number;
  values: Record<string, string>;
} {
  switch (stage.preset_engine) {
    case "gresham_ratio": {
      const { official_ratio: official, market_ratio: market } = stage.presets[index].params;
      const difference = Math.abs(market - official);
      const percent = (difference / Math.min(official, market)) * 100;
      if (!Number.isFinite(percent)) throw new Error("Invalid Gresham ratio");

      return {
        angle: Math.sign(official - market) * 10,
        values: { difference: formatNumber.format(difference), percent: (percent > 0 && percent < 0.1 ? formatNumber : formatPercent).format(percent) },
      };
    }
    case "linear_tradeoff": {
      const { slope, intercept, input } = stage.presets[index].params;
      const change = slope * input;
      const value = intercept + change;
      if (!Number.isFinite(value)) throw new Error("Invalid linear tradeoff");

      return { angle: Math.sign(change) * 10, values: { value: formatNumber.format(value) } };
    }
    case "multiplier_flow": {
      const { reserve_ratio: reserve, excess_reserve_ratio: excess, cash_ratio: cash } = stage.presets[index].params;
      const retained = reserve + excess;
      const value = (1 + cash) / (retained + cash);
      if (!Number.isFinite(value)) throw new Error("Invalid money multiplier");

      return { angle: Math.sign(cash - retained) * 10, values: { value: formatNumber.format(value) } };
    }
  }
}

function fillLossTemplate(template: string, values: Record<string, string>) {
  const required = Object.hasOwn(values, "percent") ? "{percent}" : "{value}";
  if (!template.includes(required)) throw new Error("Missing simulation metric placeholder");

  return template.replace(/\{([^{}]*)\}/g, (_, name: string) => {
    if (!Object.hasOwn(values, name)) throw new Error("Invalid simulation placeholder");
    return values[name];
  });
}

function BalanceDiagram({ angle, headline, labels }: {
  angle: number;
  headline: string;
  labels: typeof SIMULATION_LABELS.gresham_ratio;
}) {
  return (
    <div className="balance-sim-svg-box">
      <svg className="balance-sim-svg" viewBox="0 0 320 190" width="100%" height="190"
        role="img" aria-label={`${labels.diagram}：${headline}`}>
        <rect x="128" y="168" width="64" height="8" rx="4" fill="#d4d4d8" />
        <rect x="156" y="70" width="8" height="100" rx="4" fill="#a1a1aa" />
        <g className="balance-sim-beam" style={{ transform: `rotate(${angle}deg)` }}>
          <rect x="44" y="72" width="232" height="8" rx="4" fill="#18181b" />
          <line x1="68" y1="80" x2="68" y2="112" stroke="#71717a" strokeWidth="2" />
          <rect x="34" y="112" width="68" height="32" rx="10" fill="#fef3c7" stroke="#f59e0b" strokeWidth="1.5" />
          <text x="68" y="132" textAnchor="middle" fontSize="12" fontWeight="700" fill="#92400e">{labels.left}</text>
          <line x1="252" y1="80" x2="252" y2="112" stroke="#71717a" strokeWidth="2" />
          <rect x="218" y="112" width="68" height="32" rx="10" fill="#f4f4f5" stroke="#71717a" strokeWidth="1.5" />
          <text x="252" y="132" textAnchor="middle" fontSize="12" fontWeight="700" fill="#27272a">{labels.right}</text>
        </g>
        <circle cx="160" cy="76" r="7" fill="#4f46e5" />
        <rect x="20" y="14" width="280" height="30" rx="15" fill="#eef2ff" />
        <foreignObject x="20" y="14" width="280" height="30">
          <div className="balance-sim-banner">{headline}</div>
        </foreignObject>
      </svg>
    </div>
  );
}

function BalanceSubtitle({ subtitle, officialLabel }: { subtitle: string; officialLabel: string }) {
  const labelStart = subtitle.indexOf(officialLabel);
  if (labelStart === -1) {
    return <p className="stage-lead"><strong>{officialLabel}</strong> · {subtitle}</p>;
  }

  return (
    <p className="stage-lead">
      {subtitle.slice(0, labelStart)}
      <strong>{officialLabel}</strong>
      {subtitle.slice(labelStart + officialLabel.length)}
    </p>
  );
}

function FormulaBalanceSimStage({
  stage, stageNumber, nextStageKind, initialResult, onStageComplete, onBack,
}: StageProps<FormulaBalanceSimScript>) {
  const [selected, setSelected] = useState(
    initialResult?.kind === "balance_sim" ? initialResult.presetIndex : stage.initial_preset ?? 0,
  );
  const preset = stage.presets[selected];
  const labels = SIMULATION_LABELS[stage.preset_engine];
  const scenario = calculateScenario(stage, selected);
  const isGresham = stage.preset_engine === "gresham_ratio";
  const metrics = [
    { color: "emerald", label: labels.metrics[0], value: preset.hoard_text },
    { color: "amber", label: labels.metrics[1], value: preset.dominant_text },
    { color: "indigo", label: labels.metrics[2], value: fillLossTemplate(preset.loss_text, scenario.values), hint: labels.explanation },
  ];

  return (
    <section className="stage-scene">
      <div className="stage-kicker">
        <span className="stage-kicker-pill">第 {stageNumber} 幕 · 互动仿真台</span>
        {isGresham && "亲手打破比价平衡，看清“驱逐”如何发生"}
      </div>
      <h2 className="stage-headline">{stage.title}</h2>
      <BalanceSubtitle subtitle={stage.subtitle} officialLabel={stage.official_label} />

      <div className="balance-sim">
        <div className="balance-sim-presets" role="group" aria-label="仿真预设">
          {stage.presets.map((item, presetIndex) => (
            <button type="button" key={item.label} className="balance-sim-preset"
              aria-pressed={selected === presetIndex} onClick={() => setSelected(presetIndex)}>
              {item.label}
            </button>
          ))}
        </div>

        <div className="balance-sim-visual" aria-live="polite">
          <BalanceDiagram angle={scenario.angle} headline={preset.headline} labels={labels} />
          <dl className="balance-sim-metrics">
            {metrics.map(({ color, label, value, hint }) => (
              <div key={label} className={`balance-sim-metric balance-sim-metric--${color}`} title={hint}>
                <dt>{label}</dt>
                <dd>{value}{hint && <span className="balance-sim-hint">。{hint}</span>}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>

      <div className="stage-action-dock">
        <StageSubmitButton className="stage-primary accent"
          onClick={() => onStageComplete({ kind: "balance_sim", presetIndex: selected, presetLabel: preset.label })}>
          {nextStageKind === "spot_the_trap"
            ? `懂了，进入第 ${stageNumber + 1} 幕 · 迁移与抓虫排雷 →`
            : "继续学习 →"}
        </StageSubmitButton>
        {onBack && <button type="button" className="stage-ghost" onClick={onBack}>← 回看第 {stageNumber - 1} 幕</button>}
      </div>
    </section>
  );
}

function DiscreteBalanceSimStage({
  stage, stageNumber, initialResult, onStageComplete, onBack,
}: StageProps<DiscreteBalanceSimScript>) {
  const [selected, setSelected] = useState(
    initialResult?.kind === "balance_sim" ? initialResult.presetIndex : stage.initial_preset ?? 0,
  );
  const preset = stage.presets[selected];

  return (
    <GoldenStage stageNumber={stageNumber} label="微扰仿真台" title={stage.title} lead={stage.subtitle} terms={stage.inline_terms}>
      <div className="golden-panel">
        <div className="golden-pills golden-presets" role="group" aria-label="仿真预设">
          {stage.presets.map((item, index) => (
            <button type="button" key={item.label} className="golden-pill"
              aria-pressed={selected === index} onClick={() => setSelected(index)}>
              {item.label}
            </button>
          ))}
        </div>
        {preset.nodes && <NodeEdgeCanvas nodes={preset.nodes} edges={preset.edges ?? []} ariaLabel={preset.label} />}
        <dl className="golden-metrics" aria-live="polite">
          {preset.params.metrics.map(metric => (
            <div key={metric.label}>
              <dt>{metric.label}</dt>
              <dd>{metric.value}</dd>
            </div>
          ))}
        </dl>
        <p className="golden-feedback" key={selected} role="status">{preset.feedback}</p>
      </div>
      <GoldenActions onBack={onBack} onNext={() =>
        onStageComplete({ kind: "balance_sim", presetIndex: selected, presetLabel: preset.label })
      } />
    </GoldenStage>
  );
}

export function BalanceSimStage({ stage, ...props }: StageProps<BalanceSimScript>) {
  return stage.preset_engine === "discrete_states"
    ? <DiscreteBalanceSimStage stage={stage} {...props} />
    : <FormulaBalanceSimStage stage={stage} {...props} />;
}
