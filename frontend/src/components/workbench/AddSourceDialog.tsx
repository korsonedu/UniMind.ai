import { useRef, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import * as Tabs from '@radix-ui/react-tabs';
import { ArrowUpRight, BookOpen, LinkSimple, MagnifyingGlass, UploadSimple, X } from '@phosphor-icons/react';
import { t } from '@/i18n';
import { MorphButton } from '@/components/ui/morph-button';
import { useFieldFeedback } from '@/components/ui/field-feedback';
import { Progress } from '@/components/ui/progress';
import { SegmentedHighlight } from '@/components/ui/segmented-control';
import { useWorkbenchCourses } from '@/lib/workbenchApi';
import { useFileDrop } from './useFileDrop';

const extensions = ['.pdf', '.pptx', '.docx', '.md', '.txt', '.png', '.jpg', '.jpeg', '.webp', '.mp4', '.mov', '.webm', '.mp3', '.m4a', '.wav'];
const acceptedSourceFiles = extensions.join(',');
export type SourcePickerTab = 'file' | 'url' | 'course';

export function AddSourceDialog({ projectId, open, setOpen, pending, uploading, error, courseIds, initialTab = 'file', onUpload, onUrl, onCourse }: {
  projectId: number;
  open: boolean;
  setOpen: (open: boolean) => void;
  pending: boolean;
  uploading: number | null;
  error: string;
  courseIds: Set<number | null>;
  initialTab?: SourcePickerTab;
  onUpload: (files: File[]) => void;
  onUrl: (url: string) => void;
  onCourse: (id: number) => void;
}) {
  return <Dialog.Root open={open} onOpenChange={next => { if (!pending) setOpen(next); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="um-agent-project-overlay" />
      <Dialog.Content className="um-native-agent um-agent-project-dialog um-wb-dialog">
        <div className="um-wb-dialog-title">
          <Dialog.Title>{t('添加资料')}</Dialog.Title>
          <Dialog.Close asChild><button className="um-agent-icon-button" aria-label={t('关闭')} disabled={pending}><X size={17} /></button></Dialog.Close>
        </div>
        <Dialog.Description>{t('选择课件、音视频、网页或站内课程。')}</Dialog.Description>
        <SourcePicker key={initialTab} initialTab={initialTab} projectId={projectId} pending={pending} courseIds={courseIds}
          uploading={uploading} onUpload={onUpload} onUrl={onUrl} onCourse={onCourse} />
        {error && <p className="um-wb-error" role="alert">{error}</p>}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

export function SourceUploadProgress({ percent }: { percent: number }) {
  return <div className="um-wb-progress" role="status">
    <Progress value={percent} aria-label={t('上传进度')}
      className="h-1.5 bg-[var(--um-color-context)] [&>div]:bg-[var(--um-color-accent)]" />
    <span>{percent === 100 ? t('已上传，等待服务器处理…') : t('正在上传 {0}%', { 0: percent })}</span>
  </div>;
}

export function SourceFilePicker({ pending, uploading = null, onUpload }: {
  pending: boolean; uploading?: number | null; onUpload: (files: File[]) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const drop = useFileDrop(onUpload, pending);
  if (uploading !== null) return <div className="um-wb-dropzone"><SourceUploadProgress percent={uploading} /></div>;
  return <>
    <button type="button" className="um-wb-dropzone um-file-drop-target" aria-disabled={pending || undefined}
      onClick={() => { if (!pending) input.current?.click(); }} {...drop}>
      <UploadSimple className="um-file-drop-icon" size={23} />
      <strong>{t(drop['data-file-drag-active'] ? '松开以上传' : '选择文件或拖到这里')}</strong>
      <span>{t('PDF、DOCX、PPTX、MD、TXT、图片（PNG/JPG/WEBP）、音视频')}</span>
    </button>
    <input ref={input} type="file" disabled={pending} hidden multiple accept={acceptedSourceFiles} onChange={event => {
      if (event.target.files?.length) onUpload(Array.from(event.target.files));
      event.target.value = '';
    }} />
  </>;
}

function SourcePicker({ projectId, pending, uploading, courseIds, initialTab, onUpload, onUrl, onCourse }: {
  projectId: number;
  pending: boolean;
  uploading: number | null;
  courseIds: Set<number | null>;
  initialTab: SourcePickerTab;
  onUpload: (files: File[]) => void;
  onUrl: (url: string) => void;
  onCourse: (id: number) => void;
}) {
  const [tab, setTab] = useState<string>(initialTab);
  const [url, setUrl] = useState('');
  const [search, setSearch] = useState('');
  const feedback = useFieldFeedback();
  const linkField = feedback.field('url');
  const [appendFrom, setAppendFrom] = useState<number>();
  const courses = useWorkbenchCourses(projectId, search.trim(), tab === 'course');
  const rows = courses.data?.pages.flatMap(page => page.items) ?? [];

  return <Tabs.Root value={tab} onValueChange={value => { setTab(value); feedback.clear(); }}>
    <Tabs.List className="um-wb-segments um-segmented" aria-label={t('添加方式')}>
      <SegmentedHighlight />
      <Tabs.Trigger value="file" disabled={pending} data-segment-selected={tab === 'file' || undefined}><UploadSimple size={16} />{t('本地上传')}</Tabs.Trigger>
      <Tabs.Trigger value="url" disabled={pending} data-segment-selected={tab === 'url' || undefined}><LinkSimple size={16} />{t('网页链接')}</Tabs.Trigger>
      <Tabs.Trigger value="course" disabled={pending} data-segment-selected={tab === 'course' || undefined}><BookOpen size={16} />{t('站内课程')}</Tabs.Trigger>
    </Tabs.List>
    <Tabs.Content value="file" className="um-wb-picker">
      <SourceFilePicker pending={pending} uploading={uploading} onUpload={onUpload} />
    </Tabs.Content>
    <Tabs.Content value="url" className="um-wb-picker">
      <form className="um-feedback-form" noValidate onSubmit={event => {
        event.preventDefault();
        if (pending) return;
        const link = URL.canParse(url.trim()) ? new URL(url.trim()) : null;
        const valid = link?.protocol === 'https:' && !link.username && !link.password;
        if (feedback.validate(event.currentTarget, valid ? {} : { url: t('请输入公开的 HTTPS 链接。') }) && link) onUrl(link.href);
      }}>
        <label>{t('公开网页地址')}<input {...linkField.props} type="url" required maxLength={3000}
          placeholder="https://example.com/article" value={url} disabled={pending} onChange={event => setUrl(event.target.value)} /></label>
        {linkField.error}
        <MorphButton type="submit" status={pending ? 'loading' : 'idle'}
          idleLabel={t('导入网页')} loadingLabel={t('正在导入…')} />
      </form>
    </Tabs.Content>
    <Tabs.Content value="course" className="um-wb-picker">
      <label className="um-wb-course-search"><MagnifyingGlass size={17} /><input type="search" aria-label={t('搜索站内课程')}
        placeholder={t('按课程名称搜索')} value={search} onChange={event => { setAppendFrom(undefined); setSearch(event.target.value); }} /></label>
      {courses.isPending && <p role="status" className="um-wb-muted">{t('正在加载课程…')}</p>}
      {courses.isError && !courses.isFetchNextPageError && <button className="um-agent-button" onClick={() => void courses.refetch()}>{t('课程加载失败，重试')}</button>}
      {courses.isSuccess && !rows.length && <p className="um-wb-muted">{t('没有匹配的课程')}</p>}
      <ul className="um-wb-course-list">{rows.map((course, index) => <li key={course.id}
        data-motion-reveal={appendFrom !== undefined && index >= appendFrom ? 'append' : undefined}>
        <button type="button" disabled={pending || courseIds.has(course.id)} onClick={() => onCourse(course.id)}>
          <BookOpen size={17} /><span>{course.title}</span>
          {courseIds.has(course.id) ? <small>{t('已导入')}</small> : <ArrowUpRight size={15} />}
        </button>
      </li>)}</ul>
      {courses.hasNextPage && <MorphButton variant="outline" className="um-load-more" disabled={pending}
        status={courses.isFetchingNextPage ? 'loading' : courses.isFetchNextPageError ? 'error' : 'idle'}
        idleLabel={t('加载更多课程')} loadingLabel={t('加载中…')} errorLabel={t('重试加载更多')}
        onClick={() => { setAppendFrom(rows.length); void courses.fetchNextPage(); }} />}
    </Tabs.Content>
  </Tabs.Root>;
}
