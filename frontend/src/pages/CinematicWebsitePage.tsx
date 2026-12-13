import { useEffect, useState } from 'react';
import { ArrowLeft, ArrowUpRight, BookOpen, Compass, Lifebuoy, Stack } from '@phosphor-icons/react';
import { Link, useLocation } from 'react-router-dom';
import { CONTACT_EMAIL } from '@/components/ContactAdminModal';
import { SharedAccordion } from '@/components/ui/accordion';
import { useLocale } from '@/i18n';
import { CinematicSiteFooter, CinematicSiteHeader } from '@/components/landing/CinematicSiteChrome';
import { architectureLayers, blogPosts, enterpriseSteps, institutionChecklist, institutionSettings, resources, type SiteText } from '@/components/landing/websiteResources';
import '@/styles/cinematicLanding.css';
import '@/styles/cinematicWebsitePages.css';

const resourceIcons = [Compass, BookOpen, Lifebuoy, Stack];
const helpTopics: readonly [string, SiteText, string[]][] = [
  ['sign-in-help', ['登录与验证码', 'Sign-in and email codes'], ['password', 'verification']],
  ['course-help', ['机构与课程', 'Institutions and courses'], ['missing-course', 'invite']],
  ['study-help', ['资料与学习空间', 'Sources and workspaces'], ['source-import', 'missing-notes']],
  ['service-help', ['额度与客户端', 'Usage and apps'], ['usage', 'download']],
];

export default function CinematicWebsitePage() {
  const locale = useLocale();
  const english = locale === 'en';
  const copy = ([zh, en]: SiteText) => english ? en : zh;
  const { pathname, hash } = useLocation();
  const [faqOverride, setFaqOverride] = useState<{ hash: string; id: string | null } | null>(null);
  const openFaqId = faqOverride?.hash === hash ? faqOverride.id : (hash ? hash.slice(1) : null);
  const setOpenFaqId = (id: string | null) => setFaqOverride({ hash, id });
  const path = pathname.replace(/\/$/, '');
  const enterprise = path === '/enterprise';
  const blog = path === '/blog';
  const current = enterprise ? 'enterprise' : blog ? 'blog' : 'resources';
  const resource = resources.find(entry => entry.path === path);
  const page = resource ? path.split('/').at(-1) : current;
  const title = blog ? 'Blog' : copy(enterprise ? ['企业服务', 'Enterprise'] : resource?.title ?? ['资源', 'Resources']);
  const email = `mailto:${CONTACT_EMAIL}`;
  const sales = `${email}?subject=${encodeURIComponent(copy(['UniMind.ai 机构合作咨询', 'UniMind.ai institution inquiry']))}`;

  useEffect(() => {
    const previous = document.title;
    const current = `${title} | UniMind.ai`;
    document.title = current;
    return () => { if (document.title === current) document.title = previous; };
  }, [title]);

  useEffect(() => {
    if (!hash) return;
    const frame = requestAnimationFrame(() => document.getElementById(hash.slice(1))?.scrollIntoView());
    return () => cancelAnimationFrame(frame);
  }, [hash, path]);

  const textLink = (href: string, label: SiteText) => <a className="website-text-link" href={href}>
    {copy(label)} <ArrowUpRight size={15} aria-hidden="true" />
  </a>;

  const intro = (description: SiteText) => <header className="website-intro">
    {resource && <a className="website-back" href="/resources"><ArrowLeft size={15} aria-hidden="true" />{copy(['全部资源', 'All resources'])}</a>}
    <h1>{title}</h1>
    <p>{copy(description)}</p>
  </header>;

  const outline = resource && <nav className="website-outline" aria-label={copy(['本页目录', 'On this page'])}>
    {resource.entries.map(entry => <Link key={entry.id} to={`#${entry.id}`} aria-current={hash === `#${entry.id}` ? 'location' : undefined}>{copy(entry.title)}</Link>)}
  </nav>;

  return <div lang={locale} className="cinematic-landing cinematic-subpage" data-site-page={page}>
    <CinematicSiteHeader english={english} current={current} />
    <main className="wrap website-content">
      {blog && <>
        {intro(['技术报告、架构说明与产品实践。', 'Technical reports, architecture notes, and product guides.'])}
        <div className="website-blog-grid">
          {blogPosts.map(post => <a key={post.href} href={english ? post.englishHref ?? post.href : post.href}
            className={post.featured ? 'website-blog-card website-blog-featured' : 'website-blog-card'}>
            <div className="website-blog-meta">
              <span>{copy(post.category)}</span>
              <time dateTime={post.date}>{post.date.replace('-', '.')}</time>
            </div>
            <h2>{copy(post.title)}</h2>
            <p>{copy(post.summary)}</p>
            {post.metrics && <ul className="website-blog-metrics">
              {post.metrics.map(metric => <li key={metric.label[0]}>
                <strong>{metric.value}</strong>
                <span>{copy(metric.label)}</span>
              </li>)}
            </ul>}
            <span className="website-blog-more">{copy(['阅读全文', 'Read more'])}<ArrowUpRight size={16} aria-hidden="true" /></span>
          </a>)}
        </div>
      </>}

      {enterprise && <>
        <header className="website-intro enterprise-intro">
          <div>
            <h1>{title}</h1>
            <p>{copy(['把小宇带进已有课程。机构负责课程与教学，UniMind.ai 提供课程发布、学员授权和随课伴学工具。', 'Bring Xiaoyu into the courses you already teach. Your institution owns the curriculum and teaching, while UniMind.ai provides tools for publishing, enrollment, and in-lesson support.'])}</p>
            <div className="actions">
              <a className="button matte" href={sales}>{copy(['咨询机构合作', 'Contact us about enterprise'])}<ArrowUpRight aria-hidden="true" /></a>
              <a className="button glass" href="/resources/docs#institution">{copy(['查看接入流程', 'See onboarding steps'])}</a>
            </div>
          </div>
          <figure className="website-frame">
            <img src={`/screenshots/preview-dark-institution${english ? '-en' : ''}.webp`} width={1920} height={1248} alt={copy(['机构端的课程目录、处理状态及发布入口', 'The institution interface showing the course catalog, processing status, and publishing controls'])} />
            <figcaption>{copy(['机构课程管理', 'Institution course management'])}</figcaption>
          </figure>
        </header>
        <section className="website-act" aria-labelledby="enterprise-steps-title">
          <h2 id="enterprise-steps-title">{copy(['从上传课程到学员开课', 'From uploading a course to the first lesson'])}</h2>
          <ol className="website-enterprise-grid">
            {enterpriseSteps.map((step, index) => <li key={step.id}>
              <span className="website-step" aria-hidden="true">0{index + 1}</span>
              <h3>{copy(step.title)}</h3><p>{copy(step.body)}</p>
            </li>)}
          </ol>
        </section>
        <section className="website-act enterprise-learner" aria-labelledby="enterprise-learner-title">
          <div>
            <h2 id="enterprise-learner-title">{copy(['学员可以在课上问清楚', 'Learners can ask right inside a lesson'])}</h2>
            <p>{copy(['比如，学员看到了债券价格的推导，却没明白为什么要折现。他可以在视频旁直接追问。小宇根据这一段的讲稿和播放位置解释，学员沿引用回看，再接着上课。', 'A learner follows a bond-pricing derivation but wonders why cash flows are discounted. They can ask beside the video. Xiaoyu uses the playback position and transcript to explain, and a citation lets the learner revisit the segment before continuing.'])}</p>
            {textLink('/product#works', ['探索小宇的随课伴学', 'Explore Xiaoyu’s lesson support'])}
          </div>
          <figure className="website-frame">
            <img src={`/screenshots/preview-dark-lesson${english ? '-en' : ''}.webp`} width={1920} height={1248} loading="lazy" decoding="async" alt={copy(['左侧播放债券定价课节，右侧小宇结合讲稿解释', 'A bond-pricing lesson on the left and Xiaoyu explaining it with transcript context on the right'])} />
            <figcaption>{copy(['学员随课提问', 'Asking a question during a lesson'])}</figcaption>
          </figure>
        </section>
        <section className="website-closing">
          <div>
            <h2>{copy(['从一门已有课程开始', 'Start with a course you already teach'])}</h2>
            <p>{copy(['联系时可以告诉我们课程主题、现有视频资料和预计开课安排。已开通服务的机构可直接进入机构设置。', 'When you reach out, tell us the course topic, the videos you have, and when you plan to teach it. Institutions with access can go straight to settings.'])}</p>
          </div>
          <div className="actions">
            <a className="button matte" href={sales}>{copy(['咨询机构合作', 'Contact us about enterprise'])}</a>
            <a className="button glass" href={institutionSettings}>{copy(['进入机构设置', 'Open institution settings'])}</a>
          </div>
        </section>
      </>}

      {page === 'resources' && <>
        {intro(['第一次用小宇，可以跟着指南做一个项目。遇到具体操作、账号或机构接入问题，也可以直接查对应资料。', 'Build a project with the guide if you are new to Xiaoyu, or go straight to the resources for a feature, account issue, or institution setup.'])}
        <nav className="website-resource-index" aria-label={copy(['资源目录', 'Resource directory'])}>
          {resources.map((entry, index) => {
            const Icon = resourceIcons[index];
            return <a href={entry.path} key={entry.path} className={index === 0 ? 'website-featured-resource' : undefined}>
              <Icon className="website-resource-icon" size={24} aria-hidden="true" />
              <h2>{copy(entry.title)}</h2>
              <p>{copy(entry.intro)}</p>
              <span className="website-card-arrow" aria-hidden="true"><ArrowUpRight size={22} /></span>
            </a>;
          })}
        </nav>
      </>}

      {resource && page === 'getting-started' && <>
        {intro(resource.intro)}
        <nav className="website-guide-map" aria-label={copy(['入门步骤', 'Getting started steps'])}>
          {resource.entries.map((entry, index) => <Link key={entry.id} to={`#${entry.id}`} aria-current={hash === `#${entry.id}` ? 'location' : undefined}>
            <span className="website-step" aria-hidden="true">0{index + 1}</span>{copy(entry.title)}
          </Link>)}
        </nav>
        <ol className="website-guide">
          {resource.entries.map((entry, index) => <li key={entry.id} id={entry.id}>
            <span className="website-guide-number" aria-hidden="true">0{index + 1}</span>
            <div>
              <h2>{copy(entry.title)}</h2>
              <p>{copy(entry.body)}</p>
              {entry.steps && <ol className="website-operation-list">{entry.steps.map(step => <li key={step[0]}>{copy(step)}</li>)}</ol>}
              {entry.prompt && <blockquote className="website-prompt">{copy(entry.prompt)}</blockquote>}
              {entry.link && textLink(...entry.link)}
            </div>
            {entry.id === 'materials' && <figure className="website-frame">
              <img src={`/screenshots/preview-dark-path${english ? '-en' : ''}.webp`} width={1920} height={1248} loading="lazy" decoding="async" alt={copy(['学习项目的学习路径与知识块界面', 'Learning path and topics in a Xiaoyu project'])} />
              <figcaption>{copy(['在项目里按知识块推进', 'Work through the topics in your project'])}</figcaption>
            </figure>}
          </li>)}
        </ol>
        <section className="website-closing">
          <div><h2>{copy(['开始你的第一个项目', 'Start your first project'])}</h2></div>
          <a className="button matte" href="/xiaoyu">{copy(['打开小宇', 'Open Xiaoyu'])}<ArrowUpRight aria-hidden="true" /></a>
        </section>
      </>}

      {resource && page === 'manual' && <>
        {intro(resource.intro)}
        <div className="website-article website-manual">
          {outline}
          <div className="website-entries">
            {resource.entries.map(entry => <section key={entry.id} id={entry.id}>
              <h2>{copy(entry.title)}</h2>
              <p>{copy(entry.body)}</p>
              {entry.steps && <ol className="website-operation-list">{entry.steps.map(step => <li key={step[0]}>{copy(step)}</li>)}</ol>}
              {entry.link && textLink(...entry.link)}
            </section>)}
          </div>
        </div>
      </>}

      {resource && page === 'help' && <>
        {intro(resource.intro)}
        <nav className="website-help-topics" aria-label={copy(['问题分类', 'Help topics'])}>
          {helpTopics.map(([id, label]) => <Link key={id} to={`#${id}`}>{copy(label)}<ArrowUpRight size={16} aria-hidden="true" /></Link>)}
        </nav>
        <div className="website-help-layout">
          <div className="website-entries website-faq">
            {helpTopics.map(([id, label, questions]) => <section key={id} id={id}>
              <h2>{copy(label)}</h2>
              <SharedAccordion
                className="[&_.um-shared-accordion-bg]:border-[var(--rule)] [&_.um-shared-accordion-bg]:bg-[#171614]"
                itemClassName="border-b border-[var(--rule)] data-[open=true]:border-transparent"
                triggerClassName="px-3.5 py-3.5 text-[var(--text-primary)] [&_svg]:text-[var(--accent-amber)]"
                contentClassName="px-3.5 pb-4 text-[var(--text-secondary)]"
                openId={questions.includes(openFaqId ?? '') ? openFaqId : null}
                onOpenChange={nextId => setOpenFaqId(nextId)}
                items={resource.entries.filter(entry => questions.includes(entry.id)).map(entry => ({
                  id: entry.id,
                  trigger: <span id={entry.id} className="scroll-mt-6">{copy(entry.title)}</span>,
                  content: <div className="website-entry-answer">
                    <p>{copy(entry.body)}</p>
                    {entry.link && textLink(...entry.link)}
                  </div>,
                }))}
              />
            </section>)}
          </div>
          <aside className="website-support">
            <Lifebuoy size={26} weight="light" aria-hidden="true" />
            <h2>{copy(['联系支持', 'Contact support'])}</h2>
            <p>{copy(['请在邮件里说明在哪个页面遇到问题、用了什么设备和大致发生时间。', 'Tell us which page you were on, what device you used, and roughly when the issue occurred.'])}</p>
            {textLink(email, [CONTACT_EMAIL, CONTACT_EMAIL])}
          </aside>
        </div>
      </>}

      {resource && page === 'docs' && <>
        {intro(resource.intro)}
        <div className="website-article website-docs">
          {outline}
          <div className="website-entries">
            {resource.entries.map(entry => <section key={entry.id} id={entry.id}>
              <h2>{copy(entry.title)}</h2>
              <p>{copy(entry.body)}</p>
              {entry.id === 'workspaces' && <dl className="website-workspaces">
                <div><dt>{copy(['个人空间', 'Personal workspace'])}</dt><dd>{copy(['管理个人项目、资料、会话与笔记。', 'Manage personal projects, sources, conversations, and notes.'])}</dd></div>
                <div><dt>{copy(['机构空间', 'Institution workspace'])}</dt><dd>{copy(['访问机构授权的课程与学习服务。具备管理员权限的账号可管理课程、成员和邀请码。', 'Access courses and learning services granted by the institution. Administrators can manage courses, members, and invitations.'])}</dd></div>
              </dl>}
              {entry.id === 'institution' && <ol className="website-reference">
                {institutionChecklist.map(([label, body], index) => <li key={label[0]}>
                  <span className="website-step" aria-hidden="true">0{index + 1}</span><h3>{copy(label)}</h3><p>{copy(body)}</p>
                </li>)}
              </ol>}
              {entry.id === 'architecture' && <>
                <ol className="website-layers" aria-label={copy(['四层架构', 'Architecture layers'])}>
                  {architectureLayers.map(([id, label, body]) => <li key={id}>
                    <code>{id}</code><h3>{copy(label)}</h3><p>{copy(body)}</p>
                  </li>)}
                </ol>
                <p>{copy(['ULE 自研运行时沿四层执行权限复核、受控执行与追踪。视图中的操作经校验后，可以作为新的事实写回 L1。', 'The ULE runtime checks permissions, controls execution, and traces activity across all four layers. Once validated, interactions in the view can be written back to L1 as new facts.'])}</p>
              </>}
              {entry.steps && <ol className="website-operation-list">{entry.steps.map(step => <li key={step[0]}>{copy(step)}</li>)}</ol>}
              {entry.link && textLink(...entry.link)}
            </section>)}
          </div>
        </div>
      </>}
    </main>
    <CinematicSiteFooter english={english} />
  </div>;
}
