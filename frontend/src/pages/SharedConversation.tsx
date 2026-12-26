import { ArrowUpRight, LinkBreak } from '@phosphor-icons/react';
import { useQuery } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { MarkdownContent } from '@/components/MarkdownContent';
import { UniMindBrandMark } from '@/components/MobileNavPrimitives';
import { t } from '@/i18n';
import { loadShare } from '@/lib/messageShare';

export default function SharedConversation() {
  const { token = '' } = useParams();
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ['shared-messages', token],
    queryFn: ({ signal }) => loadShare(token, signal),
    retry: false, gcTime: 0,
  });

  return <main className="mx-auto flex h-dvh max-w-2xl flex-col bg-background">
    <title>{t('小宇对话')} · UniMind</title>
    <meta name="robots" content="noindex,nofollow" />
    <meta name="referrer" content="no-referrer" />
    <div className="min-h-0 flex-1 overflow-y-auto">
      <header className="flex h-36 items-start justify-between bg-[#100f0e] bg-cover bg-center px-6 py-6 text-[#f2ede5] sm:mt-6 sm:rounded-2xl"
        style={{ backgroundImage: "linear-gradient(#100f0ea8,transparent),url('/share-abstract.webp')" }}>
        <span className="text-xl font-semibold tracking-tight">UniMind</span>
        <h1 className="pt-1 text-sm">{t('小宇对话')}</h1>
      </header>
      {isPending ? <p role="status" className="p-10 text-center">{t('加载中…')}</p>
        : isError || !data?.length ? <div className="grid justify-items-center gap-4 px-6 py-20 text-center">
          <LinkBreak size={36} className="text-muted-foreground" />
          <h2 className="text-lg font-medium">{t('暂时无法查看分享')}</h2>
          <p className="text-sm text-muted-foreground">{t('链接可能已过期、被撤销，或原消息已更改。')}</p>
          <button className="min-h-11 px-4 text-primary" onClick={() => refetch()}>{t('重试')}</button>
        </div> : <article className="space-y-7 px-5 py-7 sm:px-8">
          {data.map(({ role, text }, index) => role === 'user'
            ? <p key={index} className="ml-auto w-fit max-w-[90%] whitespace-pre-wrap rounded-3xl bg-primary/10 px-4 py-3 leading-7 [overflow-wrap:anywhere]">{text}</p>
            : <section key={index}>
              <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold"><UniMindBrandMark size={21} />{t('小宇')}</h2>
              <MarkdownContent content={text} className="prose prose-sm max-w-none overflow-x-auto text-[16px] leading-7 text-foreground [overflow-wrap:anywhere] dark:prose-invert [&_table]:w-full [&_th]:text-left [&_td]:border-t [&_td]:py-2"
                components={{ img: ({ alt }) => <span>{alt}</span>, a: ({ children }) => <span>{children}</span> }} />
            </section>)}
        </article>}
    </div>
    {!isError && !!data?.length && <footer className="border-t px-5 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))]">
      <Link to={`/xiaoyu?share=${token}`} className="flex min-h-12 items-center justify-center gap-2 rounded-2xl bg-primary text-[15px] font-medium text-primary-foreground">
        {t('继续与小宇讨论')}<ArrowUpRight size={18} />
      </Link>
    </footer>}
  </main>;
}
