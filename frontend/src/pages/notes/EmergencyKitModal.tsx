import { Clock, DownloadSimple, Lightning, PushPin, X } from '@phosphor-icons/react';
import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { MarkdownContent } from '@/components/MarkdownContent';
import { MorphButton } from '@/components/ui/morph-button';
import { Button } from '@/components/ui/button';
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { t, useLocale } from '@/i18n';
import { notesApi, type EmergencyKit, type EmergencyKitFocus, type EmergencyKitResponse, type Note, type Notebook } from '@/lib/notes';

type Scope = 'all' | 'notebook';

interface Props {
  notebook: Notebook | null;
  onClose: () => void;
  onSaved: (note: Note) => void;
  trigger?: HTMLElement | null;
}

function downloadMarkdown(kit: EmergencyKit) {
  const file = new Blob([kit.markdown], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(file);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `${kit.title.replace(/[\\/:*?"<>|]/g, '-').slice(0, 100)}.md`;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function EmergencyKitModal({ notebook, onClose, onSaved, trigger }: Props) {
  useLocale();
  const [scope, setScope] = useState<Scope>(notebook ? 'notebook' : 'all');
  const [focus, setFocus] = useState<EmergencyKitFocus>('exam');
  const [result, setResult] = useState<{ data: EmergencyKitResponse; notebookId: number | null } | null>(null);
  const [generating, setGenerating] = useState(false);
  const [generationError, setGenerationError] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState(false);
  const [completed, setCompleted] = useState<Set<string>>(() => new Set());
  const generation = useRef<AbortController | null>(null);
  const instanceId = useId();
  const kit = result && !result.data.empty ? result.data : null;
  const pitfallCount = kit?.sections.find(section => section.id === 'pitfalls')?.items.length ?? 0;
  const progressLabel = t('已掌握 {done} / {total}', { done: completed.size, total: pitfallCount });

  useEffect(() => () => generation.current?.abort(), []);

  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (generation.current || saving) return;

    const request = new AbortController();
    generation.current = request;
    const notebookId = scope === 'notebook' ? notebook?.id ?? null : null;
    setGenerating(true);
    setGenerationError(false);
    setResult(null);
    setCompleted(new Set());
    setSaved(false);
    setSaveError(false);
    try {
      const data = await notesApi.generateEmergencyKit({ focus, ...(notebookId === null ? {} : { notebook_id: notebookId }) }, request.signal);
      if (!request.signal.aborted) setResult({ data, notebookId });
    } catch {
      if (!request.signal.aborted) setGenerationError(true);
    } finally {
      generation.current = null;
      if (!request.signal.aborted) setGenerating(false);
    }
  }

  function toggleCompleted(id: string, checked: boolean) {
    setCompleted(previous => {
      const next = new Set(previous);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function save() {
    if (!kit || !result || saving || saved) return;
    setSaving(true);
    setSaveError(false);
    let note: Note;
    try {
      note = await notesApi.create(result.notebookId, { title: kit.title, content: kit.markdown });
    } catch {
      setSaveError(true);
      return;
    } finally {
      setSaving(false);
    }
    setSaved(true);
    onSaved(note);
  }

  return (
    <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
      <DialogContent
        className="emergency-kit-dialog"
        showClose={false}
        onCloseAutoFocus={event => {
          if (!trigger?.isConnected) return;
          event.preventDefault();
          trigger.focus();
        }}
      >
        <DialogHeader className="emergency-kit-header">
          <div>
            <DialogTitle>{t('10 分钟专属防坑急救包')}</DialogTitle>
            <DialogDescription>{t('从自己的防坑档案和错因记录里生成复习清单。')}</DialogDescription>
          </div>
          <DialogClose asChild>
            <Button variant="ghost" size="icon" aria-label={t('关闭')}><X size={18} aria-hidden="true" /></Button>
          </DialogClose>
        </DialogHeader>

        <form className="emergency-kit-controls" onSubmit={generate}>
          <label className="emergency-kit-field">
            <span>{t('生成范围')}</span>
            <select value={scope} disabled={generating || saving} onChange={event => setScope(event.target.value as Scope)}>
              {notebook && <option value="notebook">{t('当前笔记本')} · {notebook.name}</option>}
              <option value="all">{t('全部档案')}</option>
            </select>
          </label>
          <label className="emergency-kit-field">
            <span>{t('使用场景')}</span>
            <select value={focus} disabled={generating || saving} onChange={event => setFocus(event.target.value as EmergencyKitFocus)}>
              <option value="exam">{t('考前急救')}</option>
              <option value="interview">{t('面试速通')}</option>
              <option value="review">{t('阶段复盘')}</option>
            </select>
          </label>
          <Button type="submit" disabled={generating || saving}>
            <Lightning size={16} weight="fill" aria-hidden="true" />{t('生成急救包')}
          </Button>
        </form>

        <div className="emergency-kit-reader">
          {generating && <p className="emergency-kit-status" role="status">{t('正在整理你的防坑记录…')}</p>}
          {generationError && <p className="emergency-kit-status" role="alert">{t('急救包生成失败，请重试。')}</p>}
          {result?.data.empty && <p className="emergency-kit-status" role="status">{t(result.data.message)}</p>}
          {kit && (
            <article>
              <header className="emergency-kit-summary">
                <h2>{kit.title}</h2>
                <div className="emergency-kit-badges">
                  <span><Clock size={15} aria-hidden="true" />{t('预计阅读 {minutes} 分钟', { minutes: kit.estimated_minutes })}</span>
                  <span>{t('防坑口诀 {count}', { count: kit.stats.pitfall_count })}</span>
                  <span>{t('顿悟比喻 {count}', { count: kit.stats.analogy_count })}</span>
                  <span>{t('视频救场 {count}', { count: kit.stats.rescue_count })}</span>
                </div>
                {pitfallCount > 0 && (
                  <label className="emergency-kit-progress">
                    <span aria-live="polite">{progressLabel}</span>
                    <progress value={completed.size} max={pitfallCount} />
                  </label>
                )}
              </header>
              {kit.sections.map(section => (
                <section key={section.id} className="emergency-kit-section">
                  <h3>{t(section.heading)}</h3>
                  {section.id === 'self_checks' ? section.items.map(item => (
                    <details className="emergency-kit-check" key={item.id}>
                      <summary>{item.question}</summary>
                      <MarkdownContent className="emergency-kit-prose" content={item.answer} />
                    </details>
                  )) : section.items.map(item => {
                    const isComplete = section.id === 'pitfalls' && completed.has(item.id);
                    const titleId = `${instanceId}-${section.id}-${item.id}`;
                    return (
                      <div className={`emergency-kit-item${isComplete ? ' is-complete' : ''}`} key={item.id}>
                        <h4 id={titleId}>{item.title}</h4>
                        <MarkdownContent className="emergency-kit-prose" content={item.body} />
                        {section.id === 'pitfalls' && (
                          <label className="emergency-kit-pitfall">
                            <input type="checkbox" aria-describedby={titleId} checked={isComplete} onChange={event => toggleCompleted(item.id, event.target.checked)} />
                            <span>{t('这条我稳了')}</span>
                          </label>
                        )}
                      </div>
                    );
                  })}
                </section>
              ))}
            </article>
          )}
        </div>

        {kit && (
          <footer className="emergency-kit-footer">
            {saveError && <p className="emergency-kit-status" role="alert">{t('保存失败，请重试。')}</p>}
            <MorphButton type="button" disabled={saved} onClick={() => { void save(); }}
              status={saving ? 'loading' : saved ? 'success' : saveError ? 'error' : 'idle'}
              idleLabel={<><PushPin size={16} aria-hidden="true" />{t('存为永久笔记')}</>}
              loadingLabel={t('正在保存…')} successLabel={t('已保存为永久笔记')} errorLabel={t('重试保存')} />
            <Button type="button" variant="outline" onClick={() => downloadMarkdown(kit)}>
              <DownloadSimple size={16} aria-hidden="true" />{t('导出 Markdown')}
            </Button>
          </footer>
        )}
      </DialogContent>
    </Dialog>
  );
}
