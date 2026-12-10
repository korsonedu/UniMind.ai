import { useContext, useId, useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowLeft, ArrowUpRight, BookOpenText, Cards, ClipboardText, Copy, Exam, FileText, NotePencil, Sparkle, Trash, TreeStructure } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { t } from '@/i18n';
import { MarkdownContent } from '@/components/MarkdownContent';
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { normalizeApiError } from '@/lib/apiError';
import type { useWorkbenchMotherTrees } from '@/lib/workbenchMotherTree';
import { useWorkbenchLinkedNote, useWorkbenchStudio } from '@/lib/workbenchStudioApi';
import { useWorkbenchQuestionBanks } from '@/lib/workbenchQuestionBankApi';
import type { ProjectMotherTreeSummary } from '@/types/motherTree';
import type { ProjectQuestionBankSummary, ProjectSourceSummary, StudioKind } from '@/types/workbench';
import { CreateQuestionBankDialog } from './qbank/CreateQuestionBankDialog';
import { QuestionBankModal } from './qbank/QuestionBankModal';
import { QuestionBankSection } from './qbank/QuestionBankSection';
import { FlashcardDeckView } from './FlashcardDeckView';
import { StudioQuizView } from './StudioQuizView';
import { WorkbenchKnowledgeTreePanel } from './WorkbenchKnowledgeTreePanel';
import { WorkbenchCitationContext, workbenchCitationMarkdown } from './workbenchCitations';

const creationCards = [
  { kind: 'flashcards', icon: Cards, title: '记忆闪卡', description: '翻转问答闪卡，标记掌握情况' },
  { kind: 'quiz', icon: ClipboardText, title: '出题自测', description: '围绕已选资料出题，提交后查看判分和解析' },
  { kind: 'study_guide', icon: BookOpenText, title: '资料导读', description: '提炼主线问题、概念词典与阅读脉络' },
  { kind: 'briefing', icon: FileText, title: '精华简报', description: '合并课件与讲稿，去重后生成考前串讲讲义' },
] as const;
const studioKindTitle = (kind: StudioKind) => kind === 'faq' ? '核心问答' : creationCards.find(card => card.kind === kind)!.title;

type StudioView = { kind: 'knowledge-tree' } | { kind: 'artifact'; id: string };

export function WorkbenchStudioPane({ projectId, sources, selected, motherTrees, toolboxOpenRequest, onAskXiaoYu, onOpenGraph, onOpenIntake }: {
  projectId: number;
  sources: ProjectSourceSummary[];
  selected: ProjectSourceSummary[];
  motherTrees: ReturnType<typeof useWorkbenchMotherTrees>;
  toolboxOpenRequest: number;
  onAskXiaoYu: (prompt: string) => void;
  onOpenGraph: (buildId: string) => void;
  onOpenIntake: (build?: ProjectMotherTreeSummary) => void;
}) {
  const studio = useWorkbenchStudio(projectId);
  const publishedTree = motherTrees.list.data?.find(tree => tree.status === 'COMPLETED' || tree.status === 'STREAMING');
  const treeStats = publishedTree?.stats;
  let treeDescription = t('基于已选资料或主题构建知识图谱');
  if (publishedTree?.status === 'STREAMING') {
    treeDescription = t('已保存 {0} / {1} 个知识块', {
      0: publishedTree.completed_blocks ?? 0,
      1: publishedTree.planned_blocks ?? 0,
    });
  } else if (treeStats?.block_count !== undefined && treeStats.atom_count !== undefined) {
    treeDescription = t('{0} 个块 · {1} 个细点', { 0: treeStats.block_count, 1: treeStats.atom_count });
  }
  const questionBanks = useWorkbenchQuestionBanks(projectId);
  const [creatingBank, setCreatingBank] = useState(false);
  const [createBankError, setCreateBankError] = useState<string>();
  const [activeBank, setActiveBank] = useState<ProjectQuestionBankSummary>();
  const bankOpener = useRef<HTMLElement>(null);
  const closeBank = (restoreFocus = true) => {
    setActiveBank(undefined);
    if (restoreFocus) requestAnimationFrame(() => bankOpener.current?.focus());
  };
  const citationContext = useContext(WorkbenchCitationContext);
  if (!citationContext) throw new Error('WorkbenchStudioPane requires WorkbenchCitationContext.');
  const id = useId();
  const [navigation, setNavigation] = useState<{ request: number; view: StudioView | null }>({
    request: toolboxOpenRequest, view: null,
  });
  const view = navigation.request === toolboxOpenRequest ? navigation.view : null;
  const scroll = useRef<HTMLDivElement>(null);
  const backButton = useRef<HTMLButtonElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const openerId = useRef<string>(undefined);
  const previousOpenRequest = useRef(toolboxOpenRequest);
  useLayoutEffect(() => {
    if (!scroll.current) return;
    scroll.current.scrollTop = 0;
    if (previousOpenRequest.current !== toolboxOpenRequest) {
      previousOpenRequest.current = toolboxOpenRequest;
      openerId.current = undefined;
      return;
    }
    if (scroll.current.closest('[hidden]')) return;
    if (view) {
      backButton.current?.focus();
    } else if (openerId.current) {
      const opener = document.getElementById(openerId.current);
      (opener instanceof HTMLButtonElement && !opener.disabled ? opener : title.current)?.focus();
      openerId.current = undefined;
    }
  }, [toolboxOpenRequest, view]);
  const artifact = view?.kind === 'artifact' ? studio.list.data?.find(row => row.id === view.id) : undefined;
  const linkedNote = useWorkbenchLinkedNote(projectId, artifact?.linked_note ?? null);
  const openDetail = (detail: StudioView, opener: HTMLButtonElement) => {
    openerId.current = opener.id;
    setNavigation({ request: toolboxOpenRequest, view: detail });
  };
  const backToToolbox = () => setNavigation(current =>
    current === navigation ? { request: toolboxOpenRequest, view: null } : current);
  const rememberBankOpener = (opener: HTMLElement) => {
    bankOpener.current = opener;
    // Leave any pending generation's result in the list while the question bank is open.
    openerId.current = undefined;
    setNavigation({ request: toolboxOpenRequest, view: null });
  };
  const generateHint = selected.length ? undefined : t('请在资料源中勾选至少一份已就绪的资料。');
  const error = (cause: unknown, fallback: string) => toast.error(normalizeApiError(cause, fallback).message);
  const generate = (kind: StudioKind, opener?: HTMLButtonElement) => {
    if (generateHint || studio.generate.isPending) return;
    if (opener) openerId.current = opener.id;
    studio.generate.mutate({ kind, sourceIds: selected.map(source => source.id) }, {
      onSuccess: row => setNavigation(current => current === navigation
        ? { request: toolboxOpenRequest, view: { kind: 'artifact', id: row.id } }
        : current),
      onError: cause => error(cause, '生成失败，请重试。'),
    });
  };
  const copy = async (content: string) => {
    try {
      await navigator.clipboard.writeText(content);
      toast.success(t('已复制 Markdown'));
    } catch {
      toast.error(t('复制失败，请选择正文手动复制。'));
    }
  };
  const removeArtifact = (id: string) => studio.remove.mutate(id, {
    onSuccess: backToToolbox,
    onError: cause => error(cause, '删除失败，请重试。'),
  });
  const busy = studio.remove.isPending || studio.rate.isPending || studio.submitQuiz.isPending || studio.saveNote.isPending;
  const artifactTitle = artifact && (artifact.kind === 'quiz' && artifact.title === '靶向自测' ? t('出题自测') : artifact.title);

  return <>
    <header className="um-wb-pane-header">
      {view ? <button ref={backButton} type="button" className="um-agent-button" disabled={busy} onClick={backToToolbox}>
        <ArrowLeft size={16} aria-hidden="true" />{t('返回工具箱')}
      </button> : <h2 ref={title} tabIndex={-1}>{t('工具箱')}</h2>}
    </header>
    <div className="um-wb-studio-body" ref={scroll}>
      {studio.generate.isPending && <p role="status" className="um-wb-studio-status">
        <Sparkle size={15} />{t('正在生成{0}…', { 0: t(studioKindTitle(studio.generate.variables.kind)) })}
      </p>}
      {view?.kind === 'knowledge-tree' ? <WorkbenchKnowledgeTreePanel selected={selected} motherTrees={motherTrees}
        onOpenGraph={onOpenGraph} onOpenIntake={onOpenIntake} /> : artifact ? <>
        <div className="um-wb-artifact-heading"><h3>{artifactTitle}</h3>
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <button type="button" className="um-agent-icon-button" disabled={busy || artifact.status === 'generating'}
                title={t('删除产物')} aria-label={t('删除产物')}><Trash size={17} /></button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader><AlertDialogTitle>{t('删除这份生成记录？')}</AlertDialogTitle>
                <AlertDialogDescription>{artifactTitle}</AlertDialogDescription></AlertDialogHeader>
              <AlertDialogFooter><AlertDialogCancel>{t('取消')}</AlertDialogCancel>
                <AlertDialogAction onClick={() => removeArtifact(artifact.id)}>{t('删除')}</AlertDialogAction></AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>
        {artifact.status === 'generating' ? <p role="status" className="um-wb-muted">{t('正在生成…')}</p>
          : artifact.status === 'failed' ? <div className="um-wb-note-editor">
            <p className="um-wb-error" role="alert">{artifact.error_message}</p>
            <span title={generateHint}><button type="button" className="um-agent-button" disabled={!!generateHint || studio.generate.isPending}
              onClick={() => generate(artifact.kind)}>{t('重新生成')}</button></span>
          </div> : artifact.kind === 'flashcards' ? <FlashcardDeckView key={artifact.id}
            cards={artifact.structured_payload.cards} citations={artifact.citations} {...citationContext} saving={busy}
            onRate={(cardId, mastery) => studio.rate.mutate({ id: artifact.id, cardId, mastery }, {
              onError: cause => error(cause, '掌握状态未保存，请重试。'),
            })} /> : artifact.kind === 'quiz' ? <StudioQuizView key={artifact.id}
            questions={artifact.structured_payload.questions} attempt={artifact.structured_payload.latest_attempt}
            submitting={busy} generating={studio.generate.isPending} generateHint={generateHint} {...citationContext}
            onSubmit={async answers => {
              try {
                await studio.submitQuiz.mutateAsync({ id: artifact.id, answers });
                if (scroll.current) scroll.current.scrollTop = 0;
                return true;
              } catch (cause) {
                error(cause, '自测提交失败，请重试。');
                return false;
              }
            }} onGenerate={() => generate('quiz')} /> : <>
            <div className="um-wb-studio-tools">
              {linkedNote.data ? <Link to={`/notes/${linkedNote.data.id}`} className="um-agent-button">{t('打开个人笔记')}<ArrowUpRight size={14} /></Link>
                : <button type="button" className="um-agent-button" disabled={busy || linkedNote.isLoading} onClick={() => studio.saveNote.mutate(artifact.id, {
                  onSuccess: () => toast.success(t('已保存到个人笔记')),
                  onError: cause => error(cause, '笔记保存失败，请重试。'),
                })}><NotePencil size={15} />{t('保存为个人笔记')}</button>}
              <button type="button" className="um-agent-button" onClick={() => void copy(artifact.content_markdown)}><Copy size={15} />{t('复制 Markdown')}</button>
            </div>
            <MarkdownContent className="um-wb-artifact-markdown" content={artifact.content_markdown}
              {...workbenchCitationMarkdown(artifact.citations, citationContext)} />
          </>}
      </> : !view && <>
        <div className="um-wb-studio-grid">
          <div className="um-wb-studio-action">
            <button id={`${id}-knowledge-tree`} type="button" onClick={event => openDetail({ kind: 'knowledge-tree' }, event.currentTarget)}>
              <TreeStructure size={20} weight="duotone" aria-hidden="true" /><strong>{t('知识母树')}</strong>
              <small>{treeDescription}</small>
            </button>
          </div>
          <div className="um-wb-studio-action">
            <button type="button" onClick={event => {
              rememberBankOpener(event.currentTarget);
              setCreateBankError(undefined);
              setCreatingBank(true);
            }}>
              <Exam size={20} weight="duotone" aria-hidden="true" /><strong>{t('电子题库')}</strong>
              <small>{t('将上传的题库/试卷资料 1:1 电子化，支持刷题、背题、模考与错题重刷')}</small>
            </button>
          </div>
          {creationCards.map(({ kind, title, description, icon: Icon }) => <div key={kind} title={generateHint} className="um-wb-studio-action">
            <button id={`${id}-tool-${kind}`} type="button" disabled={!!generateHint || studio.generate.isPending}
              aria-describedby={generateHint ? `${id}-source-hint` : undefined}
              onClick={event => generate(kind, event.currentTarget)} data-kind={kind}>
              <Icon size={20} weight="duotone" aria-hidden="true" /><strong>{t(title)}</strong><small>{t(description)}</small>
            </button>
          </div>)}
        </div>
        {generateHint && <p id={`${id}-source-hint`} className="um-wb-muted">{generateHint}</p>}
        <QuestionBankSection projectId={projectId} banks={questionBanks} onOpen={(bank, opener) => {
          rememberBankOpener(opener);
          setActiveBank(bank);
        }} />
        <section className="um-wb-studio-section">
          <h3>{t('生成记录')}</h3>
          {studio.list.isPending ? <p role="status" className="um-wb-muted">{t('正在读取生成记录…')}</p>
            : studio.list.isError ? <button type="button" className="um-agent-button" onClick={() => void studio.list.refetch()}>{t('生成记录读取失败，重试')}</button>
            : !studio.list.data.length ? <p className="um-wb-muted">{t('暂无生成记录')}</p>
            : <ul className="um-wb-studio-list">{studio.list.data.map(row => <li key={row.id}><button id={`${id}-artifact-${row.id}`} type="button"
              onClick={event => openDetail({ kind: 'artifact', id: row.id }, event.currentTarget)}>
              <Sparkle size={15} /><span>{row.kind === 'quiz' && row.title === '靶向自测' ? t('出题自测') : row.title}
                <small>{t(studioKindTitle(row.kind))}{row.status === 'generating' ? ` · ${t('生成中')}` : row.status === 'failed' ? ` · ${t('生成失败')}` : ''}</small></span><ArrowUpRight size={14} />
            </button></li>)}</ul>}
        </section>
      </>}
    </div>
    {creatingBank && <CreateQuestionBankDialog sources={sources} selected={selected} busy={questionBanks.create.isPending}
      error={createBankError} onClose={() => {
        setCreatingBank(false);
        requestAnimationFrame(() => bankOpener.current?.focus());
      }} onCreate={draft => {
        setCreateBankError(undefined);
        questionBanks.create.mutate(draft, {
          onSuccess: bank => { setCreatingBank(false); setActiveBank(bank); },
          onError: cause => setCreateBankError(normalizeApiError(cause, t('题库创建失败，请重试。')).message),
        });
      }} />}
    {activeBank && <QuestionBankModal key={activeBank.id} projectId={projectId} bankId={activeBank.id} title={activeBank.title}
      onClose={closeBank} onSelectSource={citationContext.onSelect} onAskXiaoYu={onAskXiaoYu} />}
  </>;
}
