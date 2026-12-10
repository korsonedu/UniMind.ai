import { useId, useState } from 'react';
import { KnowledgeBuildProgress } from '@/components/KnowledgeBuildProgress';
import { t, useLocale } from '@/i18n';
import { formatApiErrorToast } from '@/lib/apiError';
import type { ProjectLearning } from '@/lib/projectLearning';
import { sourceIsProcessing, useWorkbenchSourceActions, type SourceChange } from '@/lib/workbenchApi';
import { isBuildingMotherTree, isStoppedMotherTree, type useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import { BUILD_STOP_LABELS, type BaselineLevel, type IntentMode } from '@/types/knowledgeBuilder';
import type { ProjectMotherTreeSummary } from '@/types/motherTree';
import type { ProjectSourceSummary } from '@/types/workbench';

interface ProjectKnowledgeIntakeProps {
  project: ProjectLearning;
  motherTrees: ReturnType<typeof useWorkbenchMotherTrees>;
  selected: readonly ProjectSourceSummary[];
  onOpenSources?: () => void;
  initialBuild?: ProjectMotherTreeSummary;
  trackedBuildId?: string;
  onStartBuild?: (buildId: string, newBuild: boolean) => void;
  onRebuild?: (build: ProjectMotherTreeSummary) => void;
}

const goals = {
  quick_concept: '🔥 速通搞懂概念',
  hands_on: '🛠️ 实战上手项目',
  deep_exam: '🎓 系统啃透·备考',
} satisfies Record<IntentMode, string>;

const experience = {
  beginner: '🌱 零基础',
  intermediate: '🧭 懂点概念',
  advanced: '⚡ 有实战经验',
} satisfies Record<BaselineLevel, string>;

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
  project, motherTrees, selected, onOpenSources, initialBuild, trackedBuildId, onStartBuild, onRebuild,
}: ProjectKnowledgeIntakeProps) {
  useLocale();
  const id = useId();
  const initialSubject = (initialBuild?.subject ?? project.name).trim().slice(0, 200);
  const savedRequirements = initialBuild?.requirements;
  const [draft, setSubject] = useState<string>();
  const subject = draft ?? initialSubject;
  const [intent, setIntent] = useState<IntentMode>(() => {
    const value = savedRequirements?.intent_mode;
    return value === 'hands_on' || value === 'deep_exam' ? value : 'quick_concept';
  });
  const [baseline, setBaseline] = useState<BaselineLevel>(() => {
    const value = savedRequirements?.baseline_level;
    return value === 'intermediate' || value === 'advanced' ? value : 'beginner';
  });
  const [note, setNote] = useState(() => savedNote(savedRequirements));
  const [sourceError, setSourceError] = useState('');
  const sourceActions = useWorkbenchSourceActions(project.project_id);
  const trimmedSubject = subject.trim();
  const { list, hasActiveBuilds, pollError, create, resume, cancel } = motherTrees;
  const preparing = list.data?.find(tree => tree.status === 'PENDING' || tree.status === 'RUNNING');
  const active = preparing ?? list.data?.find(isBuildingMotherTree);
  const trackedBuild = trackedBuildId ? list.data?.find(tree => tree.id === trackedBuildId) : initialBuild;
  const candidate = trackedBuildId || initialBuild ? trackedBuild : list.data?.find(isStoppedMotherTree);
  const stopped = !preparing && candidate && isStoppedMotherTree(candidate) ? candidate : undefined;
  const busy = !!preparing || create.isPending || resume.isPending || cancel.isPending || sourceActions.isPending;
  const cancellable = preparing ?? (stopped?.status === 'PAUSED' ? stopped : undefined);

  const build = (topic: string, sources: readonly ProjectSourceSummary[]) => {
    if (busy || (!topic && !sources.length)) return;
    const customNote = note.trim();
    const requirements = topic === initialSubject && savedRequirements
      ? Object.fromEntries(Object.entries(savedRequirements).filter(([field]) => field !== 'custom_note'))
      : undefined;
    create.mutate({
      project_id: project.project_id,
      ...(topic ? { subject: topic } : {}),
      source_ids: sources.map(source => source.id),
      intent_mode: intent,
      baseline_level: baseline,
      ...(customNote ? { custom_note: customNote } : {}),
      ...(requirements ? { requirements } : {}),
    }, {
      onSuccess: tree => onStartBuild?.(tree.id, true),
    });
  };

  const attach = async (
    change: Extract<SourceChange, { type: 'upload' | 'import' }>,
    link?: NonNullable<ReturnType<typeof videoLink>>,
    launch = false,
  ) => {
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
      const longTitle = added[0].title.trim();
      const sourceTitle = (link && videoLink(longTitle) ? link.subject : longTitle).slice(0, 200);
      const shouldUseTitle = !trimmedSubject || (!initialBuild && trimmedSubject === initialSubject)
        || Boolean(videoLink(trimmedSubject));
      const topic = shouldUseTitle ? sourceTitle : trimmedSubject;
      if (shouldUseTitle) setSubject(topic);
      if (launch) {
        const addedIds = new Set(added.map(source => source.id));
        build(topic, [...added, ...selected.filter(source => !addedIds.has(source.id))]);
      }
    } catch (error) {
      setSourceError(formatApiErrorToast(error, t('资料操作失败，请重试。')));
    }
  };

  const addVideo = (link: NonNullable<ReturnType<typeof videoLink>>, launch = false) =>
    attach({ type: 'import', input: { kind: 'web_url', url: link.url } }, link, launch);

  return <section className="mx-auto my-auto grid w-full max-w-2xl gap-5 px-2 py-8 sm:px-6" aria-labelledby={`${id}-heading`}>
    <h2 id={`${id}-heading`} className="text-center text-3xl font-semibold tracking-tight sm:text-4xl">
      {t('今天想搞懂什么？')}
    </h2>
    <form className="grid gap-4" aria-busy={sourceActions.isPending || create.isPending} onSubmit={event => {
      event.preventDefault();
      const link = onOpenSources && videoLink(trimmedSubject);
      if (link) void addVideo(link, true);
      else build(trimmedSubject, selected);
    }}>
      <div className="grid gap-2 rounded-2xl border border-[var(--um-color-border)] bg-[var(--um-color-surface)] p-2 shadow-sm transition-colors focus-within:border-[var(--um-color-accent)] sm:grid-cols-[minmax(0,1fr)_auto]"
        onDragOver={event => {
          if (!onOpenSources || !event.dataTransfer.types.includes('Files')) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = busy ? 'none' : 'copy';
        }} onDrop={event => {
          if (!onOpenSources || !event.dataTransfer.files.length) return;
          event.preventDefault();
          const files = Array.from(event.dataTransfer.files).filter(file => file.name.toLowerCase().endsWith('.pdf'));
          if (files.length) void attach({ type: 'upload', files, onProgress: () => undefined });
        }}>
        <label htmlFor={`${id}-subject`} className="sr-only">{t('学习主题')}</label>
        <input id={`${id}-subject`} className="min-w-0 rounded-xl bg-transparent px-3 py-2 text-[var(--um-color-text)] focus-visible:outline-none"
          placeholder={t(onOpenSources ? '输入主题，或粘贴视频链接 / 拖入 PDF' : '输入想学的主题')}
          value={subject} maxLength={200} disabled={busy}
          onChange={event => setSubject(event.target.value)}
          onPaste={event => {
            const link = onOpenSources && videoLink(event.clipboardData.getData('text').trim());
            if (!link) return;
            event.preventDefault();
            void addVideo(link);
          }} />
        <button type="submit" className="um-agent-button um-agent-button-primary whitespace-nowrap px-4"
          disabled={busy || (!trimmedSubject && !selected.length)}>
          {t(create.isPending ? '正在创建…' : '⚡ 3 秒开局 →')}
        </button>
      </div>
      {(onOpenSources || selected.length > 0) && <div className="flex min-w-0 items-center justify-center gap-2 text-xs">
        {selected.length > 0 && <ul aria-label={t('已选资料')} className="flex min-w-0 items-center gap-1.5 overflow-x-auto">
          {selected.map(source => <li key={source.id} title={source.title}
            className="max-w-44 shrink-0 truncate rounded-full bg-[var(--um-color-selected)] px-2.5 py-1 text-[var(--um-color-text-muted)]">
            {source.title}{sourceIsProcessing(source) && ` · ${t('解析中…')}`}
          </li>)}
        </ul>}
        {onOpenSources && <button type="button" className="shrink-0 rounded-full px-2.5 py-1.5 font-medium text-[var(--um-color-accent)] hover:bg-[var(--um-color-hover)]"
          onClick={onOpenSources}>
          {t('+ 添加 PDF / 链接 / 视频')}
        </button>}
      </div>}
      {sourceActions.isPending && <p role="status" className="um-wb-muted text-center">{t('正在添加资料…')}</p>}
      {sourceError && <p role="alert" className="um-wb-error text-center">{sourceError}</p>}
      <KnowledgeColdStartAnchors intent={intent} baseline={baseline}
        onIntentChange={setIntent} onBaselineChange={setBaseline} disabled={busy} />
      <label className="block">
        <span className="sr-only">{t('补充范围')}</span>
        <input className="um-wb-studio-input text-sm" value={note} maxLength={200} disabled={busy}
          placeholder={t('可选：补充具体范围，如“只看第 3–5 章”')} onChange={event => setNote(event.target.value)} />
      </label>
    </form>
    {active && <div className="grid gap-2">
      {onStartBuild
        ? <button type="button" className="um-agent-button justify-self-start" onClick={() => onStartBuild(active.id, false)}>
          {t('打开图谱')}
        </button>
        : <KnowledgeBuildProgress build={active} />}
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
        {stopped.can_resume && <button type="button" className="um-agent-button" disabled={busy}
          onClick={() => resume.mutate(stopped.id, { onSuccess: tree => onStartBuild?.(tree.id, false) })}>
          {t(resume.isPending ? '正在续建…' : '断点续建')}
        </button>}
        {onRebuild && stopped.id !== initialBuild?.id && <button type="button" className="um-agent-button" disabled={busy}
          onClick={() => onRebuild(stopped)}>{t('补充需求并重建')}</button>}
      </div>
    </div>}
  </section>;
}
