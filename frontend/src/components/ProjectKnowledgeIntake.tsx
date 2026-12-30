import { focusComposerInput } from '@/lib/composerFocus';
import { useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { BookOpen, CaretDown, MapTrifold, UploadSimple, X } from '@phosphor-icons/react';
import { ProjectSourceChip, ProjectSourceIcon } from './workbench/ProjectSourceChip';
import type { ChatComposerControls } from '@/components/AgentChatLayout';
import { KnowledgeBuildProgress } from '@/components/KnowledgeBuildProgress';
import { DropdownMenu, DropdownMenuContent, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { acceptedSourceFiles } from './workbench/workbenchSourcePresentation';
import { SourceUploadProgress } from '@/components/workbench/AddSourceDialog';
import { MorphButton } from '@/components/ui/morph-button';
import { useFileDrop } from '@/components/workbench/useFileDrop';
import { XiaoYuComposerMark } from '@/components/XiaoYuComposerMark';
import { useTypewriter } from '@/hooks/useTypewriter';
import { t, useLocale } from '@/i18n';
import { formatApiErrorToast } from '@/lib/apiError';
import type { ProjectLearning } from '@/lib/projectLearning';
import { sourceIsProcessing, useWorkbenchCourses, useWorkbenchSourceActions, type SourceChange } from '@/lib/workbenchApi';
import { isBuildingMotherTree, isStoppedMotherTree, type useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import { useSystemStore } from '@/store/useSystemStore';
import { BUILD_STOP_LABELS, type BaselineLevel, type IntentMode } from '@/types/knowledgeBuilder';
import type { ProjectMotherTreeSummary } from '@/types/motherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

export type IntakeChoices = { intent?: IntentMode; baseline?: BaselineLevel };

interface ProjectKnowledgeIntakeProps {
  project: ProjectLearning;
  projectTitle?: ReactNode;
  controls?: ChatComposerControls;
  choices?: [IntakeChoices, (next: IntakeChoices) => void];
  inline?: 'landing' | 'chat';
  motherTrees: ReturnType<typeof useWorkbenchMotherTrees>;
  sources?: readonly ProjectSourceSummary[];
  initialBuild?: ProjectMotherTreeSummary;
  trackedBuildId?: string;
  onStartBuild?: (buildId: string) => void;
  onRebuild?: (build: ProjectMotherTreeSummary) => void;
}

const goals = {
  quick_concept: '兴趣了解',
  hands_on: '实战上手项目',
  deep_exam: '系统啃透·备考',
} satisfies Record<IntentMode, string>;

const experience = {
  beginner: '零基础',
  intermediate: '懂点概念',
  advanced: '有实战经验',
} satisfies Record<BaselineLevel, string>;

const intakePrompts = [
  '描述你想学的内容，或想完成的项目',
  '可以从一个问题开始',
  '说说你想从哪里开始',
];

const toolButton = 'inline-flex min-h-7 shrink-0 items-center gap-1 rounded-[var(--um-radius-control)] px-1.5 hover:bg-[var(--um-color-hover)] disabled:opacity-60 data-[state=open]:bg-[var(--um-color-hover)]';
const removeButton = 'grid size-7 shrink-0 place-items-center rounded-[var(--um-radius-control)] hover:bg-[var(--um-color-hover)] disabled:opacity-60';

function IntakeChoice<Value extends string>({ label, options, value, onChange, disabled }: {
  label: string;
  options: Record<Value, string>;
  value: Value | undefined;
  onChange: (value: Value | undefined) => void;
  disabled: boolean;
}) {
  const trigger = useRef<HTMLButtonElement>(null);
  const selectedLabel = value ? t(options[value]) : undefined;
  return <div data-selected={!!value}
    className="inline-flex shrink-0 items-center rounded-[var(--um-radius-control)] data-[selected=true]:bg-[var(--um-color-context)]">
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button ref={trigger} type="button" className={toolButton} disabled={disabled}
          aria-label={selectedLabel ? `${t(label)} · ${selectedLabel}` : t(label)}>
          <span key={value ?? ''} data-motion-reveal={value ? 'fade' : undefined}>{selectedLabel ?? t(label)}</span><CaretDown size={11} aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="um-native-menu um-project-intake-menu" align="end" sideOffset={8} aria-label={t(label)}>
        <DropdownMenuRadioGroup value={value ?? ''}>
          {(Object.keys(options) as Value[]).map(option => <DropdownMenuRadioItem key={option} value={option} className="pl-2 [&>span]:hidden"
            onSelect={() => onChange(option)}>{t(options[option])}</DropdownMenuRadioItem>)}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
    <span className="um-intake-choice-clear" data-visible={!!selectedLabel} inert={!selectedLabel}>
      <span><button type="button" className={removeButton} disabled={disabled || !selectedLabel}
        aria-label={t('移除 {0}', { 0: t(label) })} onClick={() => { onChange(undefined); trigger.current?.focus(); }}><X size={12} aria-hidden="true" /></button></span>
    </span>
  </div>;
}

function AnchorChoices<Value extends string>({ label, options, value, onChange, disabled }: {
  label: string;
  options: Record<Value, string>;
  value: Value;
  onChange: (value: Value) => void;
  disabled?: boolean;
}) {
  return <fieldset disabled={disabled} className="flex flex-wrap justify-center gap-2">
    <legend className="mb-2 w-full text-center text-xs font-medium text-[var(--um-color-text-muted)]">{t(label)}</legend>
    {(Object.keys(options) as Value[]).map(option => <button type="button" key={option}
      aria-pressed={value === option} onClick={() => onChange(option)}
      className="rounded-[var(--um-radius-control)] border border-[var(--um-color-border)] bg-[var(--um-color-surface)] px-3.5 py-2 text-sm transition-colors hover:border-[var(--um-color-accent)] disabled:cursor-not-allowed disabled:opacity-60 aria-pressed:border-[var(--um-color-accent)] aria-pressed:bg-[var(--um-color-selected)] aria-pressed:text-[var(--um-color-accent)]">
      {t(options[option])}
    </button>)}
  </fieldset>;
}

export function KnowledgeColdStartAnchors({ intent, baseline, onIntentChange, onBaselineChange, disabled }: {
  intent: IntentMode;
  baseline: BaselineLevel;
  onIntentChange: (value: IntentMode) => void;
  onBaselineChange: (value: BaselineLevel) => void;
  disabled?: boolean;
}) {
  return <div className="grid gap-3">
    <AnchorChoices label="学习目标" options={goals} value={intent} onChange={onIntentChange} disabled={disabled} />
    <AnchorChoices label="已有基础" options={experience} value={baseline} onChange={onBaselineChange} disabled={disabled} />
  </div>;
}

function savedNote(requirements?: Record<string, unknown>) {
  if (typeof requirements?.custom_note === 'string') return requirements.custom_note.slice(0, 200);
  const scope = Array.isArray(requirements?.scope_inclusions) ? requirements.scope_inclusions : [];
  return [requirements?.learning_goal, ...scope].filter(value => typeof value === 'string' && value.trim())
    .join(' · ').replace(/\s*\r?\n\s*/g, ' ').slice(0, 200);
}


function videoLink(value: string) {
  if (!URL.canParse(value)) return;
  const url = new URL(value);
  if (url.protocol !== 'https:' || url.username || url.password) return;
  const host = url.hostname;
  if (host === 'youtu.be' || host === 'youtube.com' || host.endsWith('.youtube.com')) {
    return { url: url.href, subject: t('YouTube 视频') };
  }
  if (host === 'b23.tv' || host === 'bilibili.com' || host.endsWith('.bilibili.com')) {
    return { url: url.href, subject: t('B 站视频') };
  }
}

export function ProjectKnowledgeIntake({
  project, projectTitle, controls, choices, inline, motherTrees, sources, initialBuild, trackedBuildId, onStartBuild, onRebuild,
}: ProjectKnowledgeIntakeProps) {
  const locale = useLocale();
  const id = useId();
  const initialSubject = (initialBuild?.subject ?? project.name).trim().slice(0, 200);
  const savedRequirements = initialBuild?.requirements;
  const [draft, setDraft] = useState(() => initialBuild ? [initialSubject, savedNote(savedRequirements)].filter(Boolean).join('\n') : '');
  const prompt = controls?.input.value ?? draft;
  const setPrompt = controls?.setDraft ?? setDraft;
  const available = sources?.filter(source => source.status !== 'failed') ?? [];
  const references = sources?.filter(source => source.is_selected) ?? [];
  const selected = references.filter(source => source.status !== 'failed');
  const [topic = '', ...details] = prompt.trim().split('\n');
  const subject = topic.trim().slice(0, 200) || (selected.length === 0 ? initialSubject : '');
  const customNote = [topic.trim().slice(200), details.join('\n').trim()].filter(Boolean).join('\n').slice(0, 200);
  const hasSources = !!sources;
  const hasControls = !!controls;
  const prompts = useMemo(() => [
    ...(hasSources ? [t('拖入文件、粘贴网页链接，或输入 / 引用资料和课程')] : []),
    ...(hasControls ? [t('直接提问，或让小宇结合项目资料回答')] : []),
    ...intakePrompts.map(prompt => t(prompt)),
  ], [locale, hasControls, hasSources]);
  const compact = inline === 'chat';
  const prefersReducedMotion = useSystemStore(state => state.reduceMotion);
  const animatePrompt = !compact && !prefersReducedMotion && !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const rebuildChoices = useState<IntakeChoices>(() => {
    const intent = savedRequirements?.intent_mode;
    const baseline = savedRequirements?.baseline_level;
    return {
      intent: intent === 'quick_concept' || intent === 'hands_on' || intent === 'deep_exam' ? intent : undefined,
      baseline: baseline === 'beginner' || baseline === 'intermediate' || baseline === 'advanced' ? baseline : undefined,
    };
  });
  const [{ intent, baseline }, setChoices] = choices ?? rebuildChoices;
  const [sourceError, setSourceError] = useState('');
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const sourceActions = useWorkbenchSourceActions(project.project_id);
  const { list, hasActiveBuilds, pollError, create, resume, cancel } = motherTrees;
  const preparing = list.data?.find(tree => tree.status === 'PENDING' || tree.status === 'RUNNING');
  const active = preparing ?? list.data?.find(isBuildingMotherTree);
  const trackedBuild = trackedBuildId ? list.data?.find(tree => tree.id === trackedBuildId) : initialBuild;
  const candidate = trackedBuildId || initialBuild ? trackedBuild : list.data?.find(isStoppedMotherTree);
  const stopped = !preparing && candidate && isStoppedMotherTree(candidate) ? candidate : undefined;
  const busy = sourceActions.isPending || (!compact && (!!preparing || create.isPending || resume.isPending || cancel.isPending));
  const parsing = selected.some(sourceIsProcessing);
  const cancellable = preparing ?? (stopped?.status === 'PAUSED' ? stopped : undefined);
  const placeholder = useTypewriter({ words: prompts, enabled: animatePrompt && !prompt && !busy,
    typingSpeed: 65, deletingSpeed: 34, pauseDuration: 1550 });

  const build = (topic: string, sources: readonly ProjectSourceSummary[]) => {
    if (busy || (!topic && !sources.length)) return;
    const requirements = topic === initialSubject && savedRequirements
      ? Object.fromEntries(Object.entries(savedRequirements).filter(([field]) => field !== 'custom_note'))
      : undefined;
    create.mutate({
      project_id: project.project_id,
      ...(topic ? { subject: topic } : {}),
      source_ids: sources.map(source => source.id),
      intent_mode: intent ?? 'quick_concept',
      baseline_level: baseline ?? 'beginner',
      ...(customNote ? { custom_note: customNote } : {}),
      requirements: { ...requirements, teaching_protocol: 'ulp-v7' },
    }, {
      onSuccess: tree => {
        controls?.setDraft(current => current === prompt ? '' : current);
        onStartBuild?.(tree.id);
      },
    });
  };

  const attach = async (change: Extract<SourceChange, { type: 'upload' | 'import' }>) => {
    if (busy) return;
    setSourceError('');
    try {
      const added = await sourceActions.mutateAsync(change);
      const failed = added.find(source => source.status === 'failed');
      if (failed) {
        setSourceError(failed.error_message || t('资料操作失败，请重试。'));
        return;
      }
      for (const source of added) {
        if (!source.is_selected) {
          await sourceActions.mutateAsync({ type: 'patch', sourceId: source.id, patch: { is_selected: true } });
        }
      }
      return added;
    } catch (error) {
      setSourceError(formatApiErrorToast(error, t('资料操作失败，请重试。')));
    }
  };

  const buildFromVideo = async (link: NonNullable<ReturnType<typeof videoLink>>) => {
    const added = await attach({ type: 'import', input: { kind: 'web_url', url: link.url } });
    if (!added?.length) return;
    const title = added[0].title.trim();
    build(videoLink(title) ? link.subject : title.slice(0, 200),
      [...added, ...selected.filter(source => source.id !== added[0].id)]);
  };

  const upload = async (files: File[]) => {
    setUploadProgress(0);
    try { await attach({ type: 'upload', files, onProgress: setUploadProgress }); }
    finally { setUploadProgress(null); }
  };
  const drop = useFileDrop(upload, !sources || busy);
  const toggleSource = async (source: ProjectSourceSummary) => {
    setSourceError('');
    try {
      await sourceActions.mutateAsync({ type: 'patch', sourceId: source.id, patch: { is_selected: !source.is_selected } });
    } catch (error) {
      setSourceError(formatApiErrorToast(error, t('资料操作失败，请重试。')));
    }
  };

  const fileInput = useRef<HTMLInputElement>(null);
  const [slash, setSlash] = useState<{ input: HTMLTextAreaElement; from: number; to: number; text: string }>();
  const [activeIndex, setActiveIndex] = useState(0);
  const search = slash?.text.replace(/^引用/, '') ?? '';
  const courses = useWorkbenchCourses(project.project_id, search, !!slash);
  const options = !slash ? [] : [
    ...(!search ? [{ title: t('本地上传'), icon: <UploadSimple size={16} />, choose: undefined }] : []),
    ...available.filter(source => !source.is_selected && source.title.toLowerCase().includes(search.toLowerCase()))
      .map(source => ({ title: source.title, icon: <ProjectSourceIcon type={source.source_type} size={16} />, choose: () => void toggleSource(source) })),
    ...(courses.data?.pages.flatMap(page => page.items) ?? [])
      .filter(course => !available.some(source => source.course_id === course.id))
      .map(course => ({ title: course.title, icon: <BookOpen size={16} />, course: true, choose: () => void attach({ type: 'import', input: { kind: 'course', course_id: course.id } }) })),
  ];
  const choose = (index: number) => {
    if (!slash || busy || !options[index]) return;
    const { input, from, to } = slash;
    setPrompt(prompt.slice(0, from) + prompt.slice(to));
    setSlash(undefined);
    const action = options[index].choose;
    if (action) action();
    else fileInput.current?.click();
    requestAnimationFrame(() => { input.focus(); input.setSelectionRange(from, from); });
  };
  const referenceLink = (
    event: React.ClipboardEvent<HTMLTextAreaElement> | React.KeyboardEvent<HTMLTextAreaElement>,
    text: string, from = event.currentTarget.selectionStart,
  ) => {
    if (!sources || busy || /\s/.test(text) || !URL.canParse(text)) return;
    const link = new URL(text);
    if (link.protocol !== 'https:' || link.username || link.password) return;
    event.preventDefault();
    const input = event.currentTarget;
    if (from < input.selectionStart) {
      setPrompt(input.value.slice(0, from) + input.value.slice(input.selectionStart));
      requestAnimationFrame(() => input.setSelectionRange(from, from));
    }
    const existing = available.find(source => source.source_url === link.href);
    if (existing) {
      if (!existing.is_selected) void toggleSource(existing);
      return;
    }
    void attach({ type: 'import', input: { kind: 'web_url', url: link.href } }).then(added => {
      if (!added?.length) setPrompt(value => value.slice(0, from) + text + value.slice(from));
    });
  };
  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const input = event.currentTarget;
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;
    if (event.key === ' ' && input.selectionStart === input.selectionEnd) {
      const before = input.value.slice(0, input.selectionStart);
      const url = before.match(/(?:^|[\s，。？！：、（“\p{Script=Han}])(https:\/\/[^\s]+)$/iu)?.[1];
      if (url) return referenceLink(event, url, before.length - url.length);
    }
    if (slash) {
      if (event.key === 'Escape') { event.preventDefault(); setSlash(undefined); }
      if (event.key === 'Enter') { event.preventDefault(); choose(activeIndex); }
      if (options.length && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
        event.preventDefault();
        const next = (activeIndex + (event.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
        setActiveIndex(next);
        input.parentElement?.querySelectorAll('[role=option]')[next]?.scrollIntoView?.({ block: 'nearest' });
      }
      return;
    }
    if (event.key === 'Backspace' && input.selectionStart === 0 && input.selectionEnd === 0 && references.length) {
      event.preventDefault();
      if (!busy) void toggleSource(references[0]);
      return;
    }
    if (!busy && !parsing) controls?.input.onKeyDown?.(event);
  };
  const field = <div className="relative min-w-0 flex-1">
    {references.length > 0 && <div role="group" className="note-mention-chips max-h-24 overflow-y-auto px-2 pt-1" aria-label={t('已添加 {0} 份资料', { 0: references.length })}>
      {references.slice().reverse().map(source => (
        <ProjectSourceChip key={source.id} source={source} muted={source.status !== 'ready'}>
          {sourceIsProcessing(source) && <span className="shrink-0">{t('解析中…')}</span>}
          {source.status === 'failed' && <span role="alert" title={source.error_message}>{t('解析失败')}</span>}
          <button type="button" disabled={busy} className="rounded p-0.5 hover:bg-[var(--um-color-hover)]"
            aria-label={t('移除引用 {0}', { 0: source.title })} onMouseDown={event => event.preventDefault()}
            onClick={() => void toggleSource(source)}><X size={12} /></button>
        </ProjectSourceChip>
      ))}
    </div>}
    <textarea rows={2} {...controls?.input} autoComplete="off"
      className={compact ? 'scrollbar-none' : 'um-project-intake-input w-full resize-none bg-transparent px-2 py-1.5 text-[var(--um-color-text)] placeholder:text-[var(--um-color-text-muted)]'}
      aria-label={inline ? controls?.input['aria-label'] : t('学习主题')}
      placeholder={compact ? t('输入 / 引用资料或课程，@ 引用笔记') : animatePrompt ? placeholder : prompts[0]}
      value={prompt} maxLength={controls ? undefined : 401} disabled={controls?.input.disabled || (busy && !sourceActions.isPending)}
      onChange={event => {
        const input = event.currentTarget;
        if (controls) controls.input.onChange?.(event);
        else setDraft(input.value);
        const to = input.selectionStart;
        const match = sources && input.value.slice(0, to).match(/(?:^|[\s，。？！\p{Script=Han}])[/／]([^\s/／]*)$/u);
        setSlash(match ? { input, from: to - match[1].length - 1, to, text: match[1] } : undefined);
        setActiveIndex(0);
      }}
      onBlur={() => setSlash(undefined)} onClick={() => setSlash(undefined)}
      onKeyDown={onKeyDown} onPaste={event => referenceLink(event, event.clipboardData.getData('text').trim())} />
    {slash && <div className={`note-mention-menu absolute start-0 z-20 w-80 max-w-full shadow-lg ${compact ? 'bottom-full mb-2' : 'top-full'}`}
      role="listbox" aria-label={t('引用资料或课程')} onMouseDown={event => event.preventDefault()}>
      {options.map((option, index) => <button type="button" key={index} role="option" aria-selected={activeIndex === index}
        onClick={() => choose(index)} disabled={busy}>
        {option.icon}<strong className="flex-1">{option.title}</strong>
        {'course' in option && <small>{t('站内课程')}</small>}
      </button>)}
      {courses.isPending && <div role="status">{t('正在加载课程…')}</div>}
      {courses.isError && <button type="button" onClick={() => void courses.refetch()}>{t('课程加载失败，重试')}</button>}
      {courses.hasNextPage && <button type="button" disabled={courses.isFetchingNextPage}
        onClick={() => void courses.fetchNextPage()}>{t('加载更多课程')}</button>}
      {courses.isSuccess && !options.length && <div role="status">{t('没有匹配的资料或课程')}</div>}
    </div>}
  </div>;
  const form = <>
    {controls?.panel}
    {sources && <input ref={fileInput} type="file" accept={acceptedSourceFiles} multiple hidden onChange={event => {
      if (event.target.files?.length) void upload(Array.from(event.target.files));
      event.target.value = '';
    }} />}
    {compact && controls ? <section className="um-file-drop-target relative" {...drop}>
      {controls.renderCompact(field, busy || parsing || !!slash)}
      {drop['data-file-drag-active'] && <span className="um-file-drop-intake-hint">{t('松开以上传')}</span>}
    </section> : <form className="grid gap-4" aria-busy={sourceActions.isPending || create.isPending} onSubmit={event => {
      event.preventDefault();
      const link = sources && videoLink(subject);
      if (link) void buildFromVideo(link);
      else build(subject, selected);
    }}>
      <div className="um-file-drop-target relative flex flex-col justify-between rounded-2xl border border-[var(--um-color-border)] bg-[var(--um-color-field)] p-2.5 shadow-sm transition-colors focus-within:border-[var(--um-color-text-muted)] um-agent-roomy-composer gap-2"
        data-composer-focus onClick={focusComposerInput} {...(sources ? drop : {})}>
        <XiaoYuComposerMark />
        {drop['data-file-drag-active'] && <span className="um-file-drop-intake-hint">{t('松开以上传')}</span>}
        {field}
        <div className="flex min-w-0 items-end gap-2 text-xs text-[var(--um-color-text-muted)]">
          <div className={`flex min-w-0 flex-1 flex-wrap items-center gap-1.5 ${controls ? '' : 'justify-end'}`}>
            <IntakeChoice label="学习目标" options={goals} value={intent} onChange={intent => setChoices({ intent, baseline })} disabled={busy} />
            <IntakeChoice label="已有基础" options={experience} value={baseline} onChange={baseline => setChoices({ intent, baseline })} disabled={busy} />
            <MorphButton type="submit" variant={controls ? "ghost" : "default"} className={controls ? "h-8 rounded-full px-2.5 text-xs text-[var(--um-color-accent)]" : "h-9 rounded-full bg-[var(--um-color-accent)] px-4 text-[var(--um-color-on-accent)] hover:bg-[var(--um-color-accent-hover)]"}
              disabled={busy || !!slash || (!subject && !selected.length)}
              status={create.isPending ? 'loading' : create.isError ? 'error' : 'idle'}
              idleLabel={<><MapTrifold size={16} aria-hidden />{t('生成知识图谱')}</>} loadingLabel={t('正在创建…')} errorLabel={t('重试创建')} />
          </div>
          {controls && <fieldset className="flex shrink-0 items-center self-center" disabled={busy || parsing || !!slash}>
            {controls.actions}
          </fieldset>}
        </div>
      </div>
    </form>}
    {uploadProgress !== null ? <SourceUploadProgress percent={uploadProgress} />
      : sourceActions.isPending && sourceActions.variables?.type !== 'patch' && <p role="status" className="um-wb-muted text-center">{t('正在添加资料…')}</p>}
    {sourceError && <p role="alert" className="um-wb-error text-center">{sourceError}</p>}
  </>;
  if (inline) return form;
  const [prefix, suffix] = t(controls ? '我们要在{0}中做什么？' : '来在{0}中构建知识图谱').split('{0}');
  const title = prefix + project.name + suffix;
  return <section className="mx-auto my-auto grid w-full max-w-2xl grid-cols-1 gap-7 px-2 py-8 sm:px-6 md:max-w-[720px] md:px-0" aria-labelledby={`${id}-heading`}>
    <h2 id={`${id}-heading`} className="um-agent-start-title" aria-label={title}>
      {projectTitle ? <>{prefix} {projectTitle} {suffix}</> : title}
    </h2>
    {form}
    {active && <div className="grid gap-2">
      <KnowledgeBuildProgress build={active} />
      {onStartBuild && <button type="button" className="um-agent-button justify-self-start" onClick={() => onStartBuild(active.id)}>
        {t('打开图谱')}
      </button>}
    </div>}
    {cancellable && <button type="button" className="um-agent-button justify-self-start"
      disabled={cancel.isPending || resume.isPending} onClick={() => cancel.mutate(cancellable.id)}>
      {t('取消构建')}
    </button>}
    {pollError && hasActiveBuilds && <p role="status" className="um-wb-muted">
      {t('暂时无法更新构建进度，正在等待下次查询。')}
    </p>}
    {stopped && <div className="grid gap-2">
      {stopped.status === 'FAILED'
        ? <p role="alert" className="um-wb-error">{stopped.error_message || t('知识母树构建失败')}</p>
        : <p role="status" className="um-wb-muted">{t(BUILD_STOP_LABELS.get(stopped.stop_reason ?? '')
          ?? (stopped.status === 'PAUSED' ? '构建已暂停' : '构建已取消'))}</p>}
      <KnowledgeBuildProgress build={stopped} />
      <div className="um-wb-studio-tools">
        {stopped.can_resume && <MorphButton type="button" className="um-agent-button" disabled={busy}
          status={resume.variables !== stopped.id ? 'idle' : resume.isPending ? 'loading' : resume.isError ? 'error' : 'idle'}
          idleLabel={t('断点续建')} loadingLabel={t('正在续建…')} errorLabel={t('重试续建')}
          onClick={() => resume.mutate(stopped.id, { onSuccess: tree => onStartBuild?.(tree.id) })} />}
        {onRebuild && stopped.id !== initialBuild?.id && <button type="button" className="um-agent-button" disabled={busy}
          onClick={() => onRebuild(stopped)}>{t('补充需求并重建')}</button>}
      </div>
    </div>}
  </section>;
}
