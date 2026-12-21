import { hasInstanceLocalCodex } from '@/lib/llmConfig';
import { focusComposerInput } from '@/lib/composerFocus';
import { useId, useMemo, useRef, useState, type Dispatch, type SetStateAction } from 'react';
import { CaretDown, X } from '@phosphor-icons/react';
import { KnowledgeBuildProgress } from '@/components/KnowledgeBuildProgress';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { AddSourceDialog, SourceUploadProgress, type SourcePickerTab } from '@/components/workbench/AddSourceDialog';
import { MorphButton } from '@/components/ui/morph-button';
import { useChipExit } from '@/components/ui/use-chip-exit';
import { useFileDrop } from '@/components/workbench/useFileDrop';
import { XiaoYuComposerMark } from '@/components/XiaoYuComposerMark';
import { useTypewriter } from '@/hooks/useTypewriter';
import { t, useLocale } from '@/i18n';
import { formatApiErrorToast } from '@/lib/apiError';
import type { ProjectLearning } from '@/lib/projectLearning';
import { sourceIsProcessing, useWorkbenchSourceActions, type SourceChange } from '@/lib/workbenchApi';
import { isBuildingMotherTree, isStoppedMotherTree, type useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import { useSystemStore } from '@/store/useSystemStore';
import { BUILD_STOP_LABELS, type BaselineLevel, type IntentMode } from '@/types/knowledgeBuilder';
import type { ProjectMotherTreeSummary } from '@/types/motherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

interface ProjectKnowledgeIntakeProps {
  project: ProjectLearning;
  motherTrees: ReturnType<typeof useWorkbenchMotherTrees>;
  sources?: readonly ProjectSourceSummary[];
  conversationDraft?: { value: string; setValue: Dispatch<SetStateAction<string>> };
  initialBuild?: ProjectMotherTreeSummary;
  trackedBuildId?: string;
  onStartBuild?: (buildId: string, newBuild: boolean) => void;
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

const toolButton = 'inline-flex min-h-7 shrink-0 items-center gap-1 rounded-md px-1.5 hover:bg-[var(--um-color-hover)] disabled:opacity-60 data-[state=open]:bg-[var(--um-color-hover)]';
const removeButton = 'grid size-7 shrink-0 place-items-center rounded-md hover:bg-[var(--um-color-hover)] disabled:opacity-60';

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
    className="inline-flex shrink-0 items-center rounded-md data-[selected=true]:bg-[var(--um-color-context)]">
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
      className="rounded-full border border-[var(--um-color-border)] bg-[var(--um-color-surface)] px-3.5 py-2 text-sm transition-colors hover:border-[var(--um-color-accent)] disabled:cursor-not-allowed disabled:opacity-60 aria-pressed:border-[var(--um-color-accent)] aria-pressed:bg-[var(--um-color-selected)] aria-pressed:text-[var(--um-color-accent)]">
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
  project, motherTrees, sources, conversationDraft, initialBuild, trackedBuildId, onStartBuild, onRebuild,
}: ProjectKnowledgeIntakeProps) {
  const locale = useLocale();
  const id = useId();
  const initialSubject = (initialBuild?.subject ?? project.name).trim().slice(0, 200);
  const savedRequirements = initialBuild?.requirements;
  const [draft, setDraft] = useState(() => initialBuild ? [initialSubject, savedNote(savedRequirements)].filter(Boolean).join('\n') : '');
  const prompt = conversationDraft?.value ?? draft;
  const setPrompt = conversationDraft?.setValue ?? setDraft;
  const selected = sources?.filter(source => source.is_selected && source.status !== 'failed') ?? [];
  const [topic = '', ...details] = prompt.trim().split('\n');
  const subject = topic.trim().slice(0, 200) || (selected.length === 0 ? initialSubject : '');
  const customNote = [topic.trim().slice(200), details.join('\n').trim()].filter(Boolean).join('\n').slice(0, 200);
  const prompts = useMemo(() => intakePrompts.map(prompt => t(prompt)), [locale]);
  const sendShortcut = useSystemStore(state => state.sendShortcut);
  const prefersReducedMotion = useSystemStore(state => state.reduceMotion);
  const animatePrompt = !prefersReducedMotion && !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const [intent, setIntent] = useState<IntentMode | undefined>(() => {
    const value = savedRequirements?.intent_mode;
    return value === 'quick_concept' || value === 'hands_on' || value === 'deep_exam' ? value : undefined;
  });
  const [baseline, setBaseline] = useState<BaselineLevel | undefined>(() => {
    const value = savedRequirements?.baseline_level;
    return value === 'beginner' || value === 'intermediate' || value === 'advanced' ? value : undefined;
  });
  const [sourceError, setSourceError] = useState('');
  const [sourceTab, setSourceTab] = useState<SourcePickerTab>();
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [addedIds, setAddedIds] = useState<string[]>([]);
  const sourceChips = useChipExit(selected, project.project_id);
  const sourceActions = useWorkbenchSourceActions(project.project_id);
  const { list, hasActiveBuilds, pollError, create, resume, cancel } = motherTrees;
  const preparing = list.data?.find(tree => tree.status === 'PENDING' || tree.status === 'RUNNING');
  const active = preparing ?? list.data?.find(isBuildingMotherTree);
  const trackedBuild = trackedBuildId ? list.data?.find(tree => tree.id === trackedBuildId) : initialBuild;
  const candidate = trackedBuildId || initialBuild ? trackedBuild : list.data?.find(isStoppedMotherTree);
  const stopped = !preparing && candidate && isStoppedMotherTree(candidate) ? candidate : undefined;
  const busy = !!preparing || create.isPending || resume.isPending || cancel.isPending || sourceActions.isPending;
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
        conversationDraft?.setValue(current => current === prompt ? '' : current);
        onStartBuild?.(tree.id, true);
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
      setAddedIds(added.filter(source => !selected.some(row => row.id === source.id)).map(source => source.id));
      return added;
    } catch (error) {
      setSourceError(formatApiErrorToast(error, t('资料操作失败，请重试。')));
    }
  };

  const attachToTopic = async (change: Extract<SourceChange, { type: 'upload' | 'import' }>, link?: ReturnType<typeof videoLink>, launch = false) => {
    const added = await attach(change);
    if (!added?.length) return;
    const longTitle = added[0].title.trim();
    const sourceTitle = (link && videoLink(longTitle) ? link.subject : longTitle).slice(0, 200);
    const shouldUseTitle = !prompt.trim() || (!initialBuild && subject === initialSubject) || Boolean(videoLink(subject));
    const topic = shouldUseTitle ? sourceTitle : subject;
    if (launch) {
      const addedIds = new Set(added.map(source => source.id));
      build(topic, [...added, ...selected.filter(source => !addedIds.has(source.id))]);
    } else if (shouldUseTitle) {
      setPrompt([topic, customNote].filter(Boolean).join('\n'));
    }
  };

  const addVideo = (link: NonNullable<ReturnType<typeof videoLink>>, launch = false) =>
    attachToTopic({ type: 'import', input: { kind: 'web_url', url: link.url } }, link, launch);

  const addSource = async (change: Extract<SourceChange, { type: 'upload' | 'import' }>) => {
    if (change.type === 'upload') setUploadProgress(0);
    try {
      if (await attach(change)) setSourceTab(undefined);
    } finally {
      setUploadProgress(null);
    }
  };

  const drop = useFileDrop(async files => {
    const pdfs = files.filter(file => file.name.toLowerCase().endsWith('.pdf'));
    if (!pdfs.length) {
      setSourceError(t('这个区域支持拖入 PDF。其他文件可通过「添加资料」上传。'));
      return;
    }
    setUploadProgress(0);
    try {
      await attachToTopic({ type: 'upload', files: pdfs, onProgress: setUploadProgress });
    } finally {
      setUploadProgress(null);
    }
  }, !sources || busy);

  const unselectSource = async (sourceId: string) => {
    setSourceError('');
    try {
      await sourceActions.mutateAsync({ type: 'patch', sourceId, patch: { is_selected: false } });
      return true;
    } catch (error) {
      setSourceError(formatApiErrorToast(error, t('资料操作失败，请重试。')));
      return false;
    }
  };

  return <section className="mx-auto my-auto grid w-full max-w-2xl gap-5 px-2 py-8 sm:px-6" aria-labelledby={`${id}-heading`}>
    <h2 id={`${id}-heading`} className="text-center text-3xl font-semibold tracking-tight sm:text-4xl">
      {t('今天想搞懂什么？')}
    </h2>
    <form className="grid gap-4" aria-busy={sourceActions.isPending || create.isPending} onSubmit={event => {
      event.preventDefault();
      const link = sources && videoLink(subject);
      if (link) void addVideo(link, true);
      else build(subject, selected);
    }}>
      <div className="um-agent-roomy-composer um-file-drop-target relative flex flex-col justify-between gap-2 rounded-2xl border border-[var(--um-color-border)] bg-[var(--um-color-field)] p-2.5 shadow-sm transition-colors focus-within:border-[var(--um-color-text-muted)]"
        data-composer-focus onClick={focusComposerInput} {...(sources ? drop : {})}>
        <XiaoYuComposerMark />
        {drop['data-file-drag-active'] && <span className="um-file-drop-intake-hint">{t('松开以上传 PDF')}</span>}
        <label htmlFor={`${id}-subject`} className="sr-only">{t('学习主题')}</label>
        <textarea id={`${id}-subject`} rows={2} className="um-project-intake-input min-w-0 resize-none bg-transparent px-2 py-1.5 text-[var(--um-color-text)] placeholder:text-[var(--um-color-text-muted)]"
          placeholder={animatePrompt ? placeholder : prompts[0]}
          value={prompt} maxLength={401} disabled={busy}
          onChange={event => setPrompt(event.target.value)}
          onKeyDown={event => {
            if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing
              || (sendShortcut !== 'enter' && !event.ctrlKey && !event.metaKey)) return;
            event.preventDefault();
            event.currentTarget.form?.requestSubmit();
          }}
          onPaste={event => {
            const link = sources && videoLink(event.clipboardData.getData('text').trim());
            if (!link) return;
            event.preventDefault();
            void addVideo(link);
          }} />
        <div className="flex min-w-0 flex-wrap items-center justify-end gap-1.5 text-xs text-[var(--um-color-text-muted)]">
          <IntakeChoice label="学习目标" options={goals} value={intent} onChange={setIntent} disabled={busy} />
          <IntakeChoice label="已有基础" options={experience} value={baseline} onChange={setBaseline} disabled={busy} />
          {sourceChips.rows.map(({ item: source, leaving, style }) => <div key={source.id} data-motion-chip=""
            className="inline-flex min-w-0 items-center rounded-md bg-[var(--um-color-context)]" style={style}
            data-chip-exiting={leaving || undefined} inert={leaving}
            data-motion-highlight={!leaving && !sourceTab && addedIds.includes(source.id) || undefined}>
            <span title={source.title} className="max-w-36 truncate pl-2">
              {source.title}{sourceIsProcessing(source) && ` · ${t('解析中…')}`}
            </span>
            <button type="button" className={removeButton} aria-label={t('移除 {0}', { 0: source.title })}
              disabled={busy || leaving} onClick={event => sourceChips.remove(source, event.currentTarget, () => unselectSource(source.id))}><X size={12} aria-hidden="true" /></button>
          </div>)}
          {sources && <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <button type="button" className={toolButton} disabled={busy}>
                {t('添加资料')}<CaretDown size={11} aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent className="um-native-menu um-project-intake-menu" align="end" sideOffset={8} aria-label={t('添加资料')}>
              <DropdownMenuItem onSelect={() => { setSourceError(''); setSourceTab('file'); }}>{t('本地上传')}</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => { setSourceError(''); setSourceTab('url'); }}>{t('网页或视频链接')}</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => { setSourceError(''); setSourceTab('course'); }}>{t('站内课程')}</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>}
          <MorphButton type="submit" className="um-agent-button um-agent-button-primary ml-1 px-3"
            disabled={busy || (!subject && !selected.length)}
            status={create.isPending ? 'loading' : create.isError ? 'error' : 'idle'}
            idleLabel={hasInstanceLocalCodex() ? t('构建知识图谱') : t('3 秒开局 →')} loadingLabel={t('正在创建…')} errorLabel={t('重试创建')} />
        </div>
      </div>
      {!sourceTab && (uploadProgress !== null ? <SourceUploadProgress percent={uploadProgress} />
        : sourceActions.isPending && sourceActions.variables?.type !== 'patch' && <p role="status" className="um-wb-muted text-center">{t('正在添加资料…')}</p>)}
      {!sourceTab && sourceError && <p role="alert" className="um-wb-error text-center">{sourceError}</p>}
    </form>
    {sources && <AddSourceDialog projectId={project.project_id} open={!!sourceTab} initialTab={sourceTab}
      setOpen={() => { setSourceTab(undefined); setSourceError(''); }} pending={sourceActions.isPending}
      uploading={uploadProgress} error={sourceError} courseIds={new Set(sources.map(source => source.course_id))}
      onUpload={files => void addSource({ type: 'upload', files, onProgress: setUploadProgress })}
      onUrl={url => void addSource({ type: 'import', input: { kind: 'web_url', url } })}
      onCourse={course_id => void addSource({ type: 'import', input: { kind: 'course', course_id } })} />}
    {active && <div className="grid gap-2">
      <KnowledgeBuildProgress build={active} />
      {onStartBuild && <button type="button" className="um-agent-button justify-self-start" onClick={() => onStartBuild(active.id, false)}>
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
          onClick={() => resume.mutate(stopped.id, { onSuccess: tree => onStartBuild?.(tree.id, false) })} />}
        {onRebuild && stopped.id !== initialBuild?.id && <button type="button" className="um-agent-button" disabled={busy}
          onClick={() => onRebuild(stopped)}>{t('补充需求并重建')}</button>}
      </div>
    </div>}
  </section>;
}
