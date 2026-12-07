import { useState } from 'react';
import { isAxiosError } from 'axios';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { t } from '@/i18n';
import api from '@/lib/api';
import { formatApiErrorToast } from '@/lib/apiError';
import {
  DEEPSEEK_MODELS,
  getCustomLLMHeaders,
  LLMConfigurationError,
  saveLLMConfig,
  type DeepSeekModel,
  type LLMComputeConfig,
  type LLMComputeMode,
} from '@/lib/llmConfig';
import type { AIUsage } from '@/types/learning';

const choices: { mode: LLMComputeMode; label: string }[] = [
  { mode: 'platform', label: '平台基础额度（默认）' },
  { mode: 'user_api_key', label: '自有 DeepSeek API Key' },
];

interface Props {
  config: LLMComputeConfig;
  onConfigChange: (config: LLMComputeConfig) => void;
  usage: AIUsage;
}

interface ConnectionTest {
  ok: boolean;
  model: string;
  latency_ms: number;
}

const connectionFailed = '连接 DeepSeek 失败，请检查 API Key 和模型。';

function diagnostic(error: unknown, fallback: string): string {
  if (error instanceof LLMConfigurationError) return error.message;
  return isAxiosError(error) && error.response ? formatApiErrorToast(error, fallback) : t(fallback);
}

export function ComputeSourceCard({ config, onConfigChange, usage }: Props) {
  const [mode, setMode] = useState(config.mode);
  const [apiKey, setApiKey] = useState(config.apiKey);
  const [model, setModel] = useState(config.model);
  const [showKey, setShowKey] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ message: string; error?: boolean }>();

  function byokConfig(): LLMComputeConfig {
    return { mode: 'user_api_key', apiKey: apiKey.trim(), model };
  }

  function activate(next: LLMComputeConfig) {
    setFeedback(undefined);
    setShowKey(false);
    try {
      saveLLMConfig(next);
      onConfigChange(next);
      setMode(next.mode);
    } catch (error) {
      setFeedback({ message: diagnostic(error, '算力来源设置失败，请重试。'), error: true });
    }
  }

  function chooseMode(next: LLMComputeMode) {
    if (next === 'platform') {
      activate({ ...config, mode: 'platform' });
    } else {
      setFeedback(undefined);
      setShowKey(false);
      setMode(next);
    }
  }

  async function testConnection() {
    setBusy(true);
    setFeedback(undefined);
    try {
      const { data } = await api.post<ConnectionTest>('/users/learning/llm-test/', {}, {
        headers: getCustomLLMHeaders(byokConfig()),
      });
      if (!data.ok) throw new Error(connectionFailed);
      setFeedback({ message: t('连接成功，模型 {0}，耗时 {1} 毫秒。', { 0: data.model, 1: data.latency_ms }) });
    } catch (error) {
      setFeedback({ message: diagnostic(error, connectionFailed), error: true });
    } finally {
      setBusy(false);
    }
  }

  return <section className="mt-6 rounded-xl border p-4 sm:p-5" aria-labelledby="llm-compute-title">
    <h3 id="llm-compute-title" className="font-medium">{t('算力与配额来源')}</h3>
    <fieldset disabled={busy} className="mt-3 flex flex-wrap gap-x-5 gap-y-3">
      <legend className="sr-only">{t('算力与配额来源')}</legend>
      {choices.map(choice => <label key={choice.mode} className="flex items-center gap-2 text-sm">
        <input type="radio" name="llm-compute-mode" checked={mode === choice.mode} onChange={() => chooseMode(choice.mode)} />
        {t(choice.label)}
      </label>)}
    </fieldset>

    {mode === 'platform' && <p className="mt-4 text-sm text-muted-foreground">
      {usage.unlimited ? t('本周平台额度不限。') : t('本周平台额度剩余 {0} 次。', { 0: usage.remaining ?? 0 })}
    </p>}

    {mode === 'user_api_key' && <fieldset disabled={busy} className="mt-4 space-y-3">
      <legend className="sr-only">{t('自有 DeepSeek API Key')}</legend>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="min-w-0 space-y-1">
          <label className="text-sm" htmlFor="llm-api-key">DeepSeek API Key</label>
          <div className="flex gap-2">
            <Input id="llm-api-key" className="min-w-0" type={showKey ? 'text' : 'password'} spellCheck={false} autoComplete="off" value={apiKey} onChange={event => { setApiKey(event.target.value); setFeedback(undefined); }} />
            <Button type="button" variant="outline" onClick={() => setShowKey(visible => !visible)}>{t(showKey ? '隐藏密钥' : '显示密钥')}</Button>
          </div>
        </div>
        <div className="space-y-1">
          <label className="text-sm" htmlFor="llm-model">{t('模型名称')}</label>
          <select id="llm-model" className="um-focus-field h-10 w-full rounded-lg border border-input bg-background px-3 text-sm" value={model} onChange={event => { setModel(event.target.value as DeepSeekModel); setFeedback(undefined); }}>
            {DEEPSEEK_MODELS.map(name => <option key={name} value={name}>{name}</option>)}
          </select>
        </div>
      </div>
      <p className="text-sm text-muted-foreground">{t('密钥保存在当前设备。启用后，小宇问答及支持的学习操作使用你的 DeepSeek 额度。')}</p>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" disabled={!apiKey.trim()} onClick={() => void testConnection()}>{t('测试连通性')}</Button>
        <Button type="button" disabled={!apiKey.trim()} onClick={() => activate(byokConfig())}>{t('保存并在本地启用')}</Button>
      </div>
    </fieldset>}

    {feedback && <p className={feedback.error ? 'mt-3 text-sm text-destructive' : 'mt-3 text-sm text-muted-foreground'} role={feedback.error ? 'alert' : 'status'}>{feedback.message}</p>}
  </section>;
}
