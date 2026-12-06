import { t, useLocale } from '@/i18n';
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { Spinner, Check, XCircle, ArrowRight, House } from '@phosphor-icons/react';
import { isAxiosError } from 'axios';
import { cn } from '@/lib/utils';
import api from '@/lib/api';

const POLL_INITIAL = 2000;
const MAX_ATTEMPTS = 30;

function readReturnedOrder() {
  const params = new URLSearchParams(window.location.search);
  const tradeOrder = params.get('out_trade_no')?.match(/^unimind-([1-9]\d{0,18})-\d{14}$/)?.[1];
  return [params.get('order_id'), tradeOrder, sessionStorage.getItem('last_order_id')]
    .find(id => id && /^[1-9]\d{0,18}$/.test(id));
}

export function PaymentResult() {
  useLocale();
  const navigate = useNavigate();
  const [orderId] = useState(readReturnedOrder);
  const [status, setStatus] = useState<'checking' | 'paid' | 'unconfirmed'>(() => orderId ? 'checking' : 'unconfirmed');
  const [mounted, setMounted] = useState(false);

  useEffect(() => { requestAnimationFrame(() => setMounted(true)); }, []);

  useEffect(() => {
    if (!orderId) return;

    let cancelled = false;
    let attempts = 0;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const { data } = await api.get(`/payments/orders/${orderId}/`);
        if (cancelled) return;
        if (data.status === 'paid') {
          setStatus('paid');
          if (sessionStorage.getItem('last_order_id') === orderId) {
            sessionStorage.removeItem('last_order_id');
          }
          return;
        }
        if (['cancelled', 'refunded', 'expired'].includes(data.status)) {
          setStatus('unconfirmed');
          return;
        }
      } catch (error) {
        if (cancelled) return;
        if (isAxiosError(error) && error.response?.status === 404) {
          setStatus('unconfirmed');
          return;
        }
      }
      if (cancelled) return;
      attempts += 1;
      if (attempts >= MAX_ATTEMPTS) setStatus('unconfirmed');
      else timer = setTimeout(poll, POLL_INITIAL);
    };
    void poll();
    return () => { cancelled = true; clearTimeout(timer); };
  }, [orderId]);

  return (
    <>
      <div className="fixed inset-0 pointer-events-none z-0 opacity-[0.015]"
        style={{ backgroundImage: `url("data:image/svg+xml,%3Csvg viewBox='0 0 256 256' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='4' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E")` }}
      />
      <div className="relative z-10 min-h-screen flex flex-col items-center justify-center px-4"
        style={{ background: 'radial-gradient(ellipse 60% 50% at 50% 50%, rgba(120,120,120,0.04) 0%, transparent 60%), #08080A' }}>

        <div className={cn(
          'w-full max-w-[320px] text-center space-y-6',
          'motion-safe:transition-all motion-safe:duration-[180ms] motion-safe:ease-out',
          mounted ? 'translate-y-0 opacity-100' : 'translate-y-3 opacity-0',
        )}>

          {status === 'checking' && (
            <div className="space-y-5">
              <Spinner className="h-8 w-8 animate-spin text-white/[0.10] mx-auto" />
              <div className="space-y-2">
                <h3 className="text-[15px] font-extrabold text-white/50 tracking-tight">{t('确认支付状态')}</h3>
                <p className="text-[12px] text-white/15 font-semibold">{t('正在查询支付结果&hellip;')}</p>
              </div>
            </div>
          )}

          {status === 'paid' && (
            <div className="space-y-5">
              <div className="relative mx-auto w-16 h-16">
                <div className="absolute inset-0 rounded-full bg-emerald-500/[0.06] scale-150" />
                <div className="absolute inset-0 rounded-full bg-emerald-500/[0.03] scale-[1.8] motion-safe:animate-pulse" />
                <div className="relative h-16 w-16 rounded-full bg-emerald-500/[0.08] flex items-center justify-center ring-1 ring-emerald-500/[0.08]">
                  <Check className="h-7 w-7 text-emerald-400/80" />
                </div>
              </div>
              <div className="space-y-1.5">
                <h3 className="text-[15px] font-extrabold text-white/80 tracking-tight">{t('支付成功')}</h3>
              </div>
              <Button variant="apple" className="h-10 px-6 rounded-xl text-[13px] font-extrabold gap-2 bg-background text-foreground hover:bg-white/90 shadow-lg shadow-white/5"
                onClick={() => navigate('/billing', { replace: true })}>
                {t('查看学习服务与账单')}<ArrowRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          )}

          {status === 'unconfirmed' && (
            <div className="space-y-5">
              <div className="h-16 w-16 mx-auto rounded-full bg-amber-500/[0.06] flex items-center justify-center ring-1 ring-amber-500/[0.06]">
                <XCircle className="h-7 w-7 text-amber-400/40" />
              </div>
              <div className="space-y-1.5">
                <h3 className="text-[15px] font-extrabold text-white/50 tracking-tight">{t('支付尚未确认')}</h3>
                <p className="text-[12px] text-white/15 font-semibold leading-relaxed">
                  {t('暂未确认支付成功，请在账单中查看最新状态。')}</p>
              </div>
              <div className="space-y-2">
                <Button variant="apple" className="w-full h-10 rounded-xl text-[13px] font-extrabold bg-background text-foreground hover:bg-white/90"
                  onClick={() => navigate('/billing', { replace: true })}>
                  {t('返回学习服务与账单')}</Button>
                <Button variant="outline" className="w-full h-10 rounded-xl text-[13px] font-extrabold border-background/[0.06] text-white/30 hover:text-white/60 hover:bg-white/[0.03] gap-2"
                  onClick={() => navigate('/', { replace: true })}>
                  <House className="h-3.5 w-3.5" /> {t('返回首页')}</Button>
              </div>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
