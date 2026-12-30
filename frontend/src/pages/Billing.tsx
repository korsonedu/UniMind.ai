import { t, useLocale } from '@/i18n';
import { useEffect, useState } from 'react';
import api from '@/lib/api';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { OdometerNumber } from '@/components/ui/odometer-number';
import { Progress } from '@/components/ui/progress';
import { ContactAdminModal } from '@/components/ContactAdminModal';
import { ComputeSourceCard } from '@/components/settings/ComputeSourceCard';
import { getLLMConfig, isLocalCodexBackend } from '@/lib/llmConfig';
import { useAuthStore } from '@/store/useAuthStore';
import { useSystemStore } from '@/store/useSystemStore';
import type { LearningAccess } from '@/types/learning';
import { learningDate, learningPrice, learningReset } from '@/types/learning';
import '@/styles/settings.css';

interface Order { id: number; product_name: string; status: string; amount_cents: number; created_at: string; }

export function BillingPage() {
  const accountId = useAuthStore(state => state.user?.account_id ?? state.user?.id);
  return <BillingContent key={accountId} />;
}

function BillingContent() {
  const locale = useLocale();
  const setPageHeader = useSystemStore(state => state.setPageHeader);
  const [access, setAccess] = useState<LearningAccess | null>(null);
  const [nextPage, setNextPage] = useState(0);
  const [loadingOrders, setLoadingOrders] = useState(false);
  async function loadMore() {
    setLoadingOrders(true);
    try {
      const { data } = await api.get<Order[]>('/payments/orders/', { params: { page: nextPage } });
      setOrders(old => [...old, ...data.filter(order => !old.some(o => o.id === order.id))]);
      setNextPage(data.length === 20 ? nextPage + 1 : 0);
    } finally { setLoadingOrders(false); }
  }
  const [orders, setOrders] = useState<Order[]>([]);
  const [error, setError] = useState('');
  const [contactOpen, setContactOpen] = useState(false);
  const [llmConfig, setLLMConfig] = useState(getLLMConfig);
  const [codexBridgeActive, setCodexBridgeActive] = useState(false);
  useEffect(() => { setPageHeader(t('我的服务')); return () => setPageHeader(''); }, [setPageHeader, locale]);
  const load = () => {
    void Promise.all([api.get<LearningAccess>('/users/learning/access/'), api.get<Order[]>('/payments/orders/')])
      .then(([rights, history]) => { setAccess(rights.data); setOrders(history.data); setNextPage(history.data.length === 20 ? 2 : 0); })
      .catch(() => setError(t('我的服务加载失败，请重试。')));
  };
  useEffect(load, []);
  const usagePercent = access?.ai_usage.limit ? Math.min(100, Math.round(access.ai_usage.used / access.ai_usage.limit * 100)) : 0;
  const [remainingPrefix, remainingSuffix] = t('{0} 次', { 0: '\u0000' }).split('\u0000');
  const referralExpiry = access?.referral_membership_expires_at;
  const instanceCodex = access?.instance_compute_source === 'local_codex';
  const status: Record<string, string> = { paid: t('已支付'), pending: t('待支付'), refunded: t('已退款'), expired: t('已过期'), cancelled: t('已取消') };
  const cohortStates: Record<string, string> = { active: t('服务中'), scheduled: t('尚未开始'), expired: t('已结束'), disabled: t('已停用') };
  return <main className="um-billing-page max-w-4xl mx-auto py-6 space-y-8">
    <header className="flex flex-wrap justify-between items-center gap-4"><h1 className="text-2xl font-semibold">{t('我的服务')}</h1><div className="flex gap-3"><Button variant="outline" onClick={() => setContactOpen(true)}>{t('联系我们')}</Button></div></header>
    {error ? <div role="alert"><p>{error}</p><Button variant="outline" onClick={() => { setError(''); load(); }}>{t('重试')}</Button></div> : !access ? <p role="status">{t('正在加载…')}</p> : <>
      <section><h2 className="font-medium">{t('当前身份')}</h2><p className="mt-3">{access.ai_usage.unlimited ? t('管理员') : access.is_course_student ? t('课程学员') : t('注册学生')}</p>{(!access.is_course_student || !access.cohort?.starts_on || !access.cohort.ends_on) && <p className="mt-2 text-sm text-muted-foreground">{access.is_course_student ? t('课程访问权限与服务日期以当前授权为准。') : t('可以观看公开课并使用基础小宇问答额度。')}</p>}
        {access.cohort ? <div className="mt-3 space-y-1 text-sm"><p>{access.cohort.name} · {access.cohort.target_year}{t('届 ·')} {cohortStates[access.cohort.state]}</p><p>{t('服务日期：')}{access.cohort.starts_on} {t('至')} {access.cohort.ends_on}{t('（上海日期，含结束当日）')}</p><p>{t('实际考试日期：')}{access.cohort.exam_date || t('待教研设置')}</p>{!access.cohort.service_active && <p className="text-muted-foreground">{t('该批次当前未向此账号提供全权益，历史学习记录保留。')}</p>}</div> : access.is_course_student && !access.ai_usage.unlimited && <p className="mt-3 text-sm text-muted-foreground">{t('沿用原手工课程授权，尚未分配年度批次；请联系我们核对服务日期。')}</p>}
      </section>
      {referralExpiry && <section>
        <h2 className="font-medium">{t('好友邀请会员')}</h2>
        <p className="mt-2 text-sm text-muted-foreground">{t('有效至 {0}', { 0: learningReset(referralExpiry) })}</p>
      </section>}
      <section className="border-y py-6">
        <div className="um-billing-ai-heading flex flex-wrap items-center gap-2">
          <h2 className="font-medium">{t('本周 AI 问答')}</h2>
          {instanceCodex && <Badge variant="secondary">{t('当前使用：本机实例 Codex（免扣周额度）')}</Badge>}
          {!instanceCodex && llmConfig.mode === 'user_api_key' && <Badge variant="secondary">{t('当前使用：自有 DeepSeek API Key（对话、工作室和答题批改免扣周额度）')}</Badge>}
          {!instanceCodex && llmConfig.mode === 'local_codex' && <Badge variant="secondary">{t(
            codexBridgeActive && isLocalCodexBackend() ? '当前使用：本地 Codex 配额（免扣周额度）' : '已选择本地 Codex 配额',
          )}</Badge>}
        </div>
        <p className="mt-2 text-sm text-muted-foreground">{t(instanceCodex
          ? '以下为本账号的平台额度记录。'
          : '个人空间与机构 Workspace 的学习内容独立，仅共用以下账号 AI 额度。')}</p>
        <div className="mt-3 text-2xl font-semibold tabular-nums">
          <OdometerNumber value={access.ai_usage.used} />
          <span className="text-sm font-normal text-muted-foreground"> / {access.ai_usage.unlimited ? t('不限') : access.ai_usage.configured ? access.ai_usage.limit : t('待配置')} {t('次基础额度')}</span>
        </div>
        {access.ai_usage.configured && !access.ai_usage.unlimited && <div className="mt-4 space-y-2"><div className="flex justify-between text-sm text-muted-foreground"><span>{t('基础额度已用')}</span><OdometerNumber value={`${usagePercent}%`} className="tabular-nums" /></div><Progress value={usagePercent} role="progressbar" aria-label={t('本周基础额度使用进度')} aria-valuemin={0} aria-valuemax={100} aria-valuenow={usagePercent} aria-valuetext={t('已用 {0} / {1} 次基础额度', { 0: access.ai_usage.used, 1: access.ai_usage.limit })} /></div>}
        <p className="mt-2 text-sm">
          {t('剩余可用：')}
          {access.ai_usage.unlimited
            ? t('不限')
            : <>{remainingPrefix}<OdometerNumber value={access.ai_usage.remaining ?? 0} />{remainingSuffix}</>}
          {access.ai_usage.addon_remaining > 0 && t('，其中已购额度 {0} 次', { 0: access.ai_usage.addon_remaining })}
        </p>
        <p className="mt-2 text-sm text-muted-foreground">{instanceCodex
          ? t('平台基础额度按上海时间自然周恢复，下次恢复时间为 {0}。', { 0: learningReset(access.ai_usage.resets_at) })
          : <>{t('基础额度按上海时间自然周恢复，下次恢复：')}{learningReset(access.ai_usage.resets_at)}{t('。对话按成功答复、建库按有效处理单元、批改按有效 AI 评阅题数计次，整卷保存后结算。')}</>}</p>
        {!instanceCodex && !access.ai_usage.configured && <p className="mt-2 text-sm text-muted-foreground">{t('基础周额度尚未配置，请联系我们确认。')}</p>}
        {!instanceCodex && llmConfig.mode === 'platform' && access.ai_usage.remaining === 0 && access.ai_usage.configured && <p className="mt-2 text-sm text-muted-foreground">{t('本周额度已用完，可以等待恢复或联系我们。')}</p>}
        {instanceCodex
          ? <section className="mt-6 rounded-xl border p-4 sm:p-5" aria-labelledby="instance-compute-title">
            <h3 id="instance-compute-title" className="font-medium">{t('算力与配额来源')}</h3>
            <p className="mt-3 text-sm text-muted-foreground">{t('此调试实例的小宇问答、Studio 生成和后台模型任务统一使用本机 Codex 配额。')}</p>
          </section>
          : <ComputeSourceCard config={llmConfig} onConfigChange={setLLMConfig} onCodexBridgeStatusChange={setCodexBridgeActive} />}
      </section>
      {access.addons.length > 0 && <section><h2 className="font-medium mb-3">{t('已购 AI 额度')}</h2><ul className="divide-y">{access.addons.map(addon => <li key={addon.id} className="py-4"><p>{addon.name}</p><p className="text-sm mt-2 text-muted-foreground">{t('剩余 {0} 次，有效至 {1}', { 0: Math.max(0, addon.ai_calls - addon.used_calls - (addon.pending || 0)), 1: learningDate(addon.expires_at) })}{!!addon.pending && t('，处理中 {0} 次', { 0: addon.pending })}</p></li>)}</ul></section>}
      <section><h2 className="font-medium mb-3">{t('购买记录')}</h2><ul className="divide-y">{orders.map(order => <li key={order.id} className="flex flex-wrap justify-between gap-3 py-4 text-sm"><div><p>{order.product_name}</p><p className="mt-1 text-muted-foreground">{learningDate(order.created_at)}</p></div><p>{learningPrice(order.amount_cents)} · {status[order.status] || order.status}</p></li>)}</ul>{nextPage > 0 && <Button variant="ghost" disabled={loadingOrders} onClick={() => void loadMore().catch(() => {})}>{t('加载更多')}</Button>}{!orders.length && <p className="text-sm text-muted-foreground">{t('暂无购买记录。线下课程付费不在此生成订单。')}</p>}</section>
    </>}
    <ContactAdminModal open={contactOpen} onOpenChange={setContactOpen} />
  </main>;
}
