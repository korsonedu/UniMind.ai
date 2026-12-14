import { useProtectedMedia } from '@/hooks/useProtectedMedia';
import { ProtectedMediaLink } from '@/components/ProtectedMediaLink';
import { t, useLocale } from '@/i18n';
import { useSystemStore, type ExperiencePreferences } from '@/store/useSystemStore';
import type { Course } from '@/types/api';
import React, { useState, useEffect, useRef, useCallback, useContext } from 'react';
import { createPortal, flushSync } from 'react-dom';
import { useLocation, useParams, useSearchParams } from 'react-router-dom';
import { isAxiosError } from 'axios';
import { Play, Pause, Star, FileText, Download, ArrowsOut, ArrowsIn, ClosedCaptioning, SpeakerHigh, SpeakerX } from '@phosphor-icons/react';
import api from '@/lib/api';
import { useInstitutionStore } from '@/store/useInstitutionStore';
import { useAuthStore } from '@/store/useAuthStore';
import { OutlinePanel } from '@/components/course/OutlinePanel';
import { SubtitlesOverlay } from '@/components/course/SubtitlesOverlay';
import { CourseChatPanel } from '@/components/course/CourseChatPanel';
import ProjectCourseChat from '@/components/course/ProjectCourseChat';
import { SegmentedHighlight } from '@/components/ui/segmented-control';
import { CourseWorkbenchToolbar } from '@/components/course/CourseWorkbenchToolbar';
import { companionProjectId, companionSeconds } from '@/lib/companionVideo';
import { isPersonalWorkspace } from '@/lib/workbenchMode';
import { toast } from 'sonner';
import { shouldTogglePlayback } from './videoLessonKeyboard';
import { useLearningSession } from '@/hooks/useLearningSession';
import { useDesktopStore } from '@/lib/desktop';
import { useIsMobile } from '@/lib/useIsMobile';
import { CourseSidebarContext, ProjectChatSidebarContext, useNotesSidebarAvailability } from '@/components/WorkspaceContext';
import '@/styles/course-lesson.css';

const formatTime = (s: number) => {
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${sec.toString().padStart(2, '0')}`;
};

interface VideoLessonProps {
  workbenchVideo?: boolean;
  missingCourse?: React.ReactNode;
  isFavorite?: boolean;
  favoritePending?: boolean;
  onFavoriteChange?: () => void;
}

export const VideoLesson: React.FC<VideoLessonProps> = ({
  workbenchVideo = false, missingCourse, isFavorite = false, favoritePending = false, onFavoriteChange,
}) => {
  useLocale();
  const isPhone = useIsMobile();
  const [mobileTab, setMobileTab] = useState<'intro' | 'outline' | 'materials' | 'chat'>('intro');
  const hasCourseCatalog = useInstitutionStore(state => state.hasCourseCatalog);
  const { id } = useParams();
  const { key: locationKey } = useLocation();
  const [searchParams] = useSearchParams();
  const linkedSeconds = companionSeconds(searchParams);
  const personal = isPersonalWorkspace();
  const requestedProject = Number(searchParams.get('project'));
  const projectId = personal ? companionProjectId(searchParams)
    : Number.isSafeInteger(requestedProject) && requestedProject > 0 ? requestedProject : null;
  const workbenchProject = workbenchVideo ? projectId : null;
  const linkedConversation = searchParams.get('conversation') || undefined;
  const userId = useAuthStore(s => s.user?.id);
  const desktopState = useDesktopStore(s => s.state);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const videoContainerRef = useRef<HTMLDivElement | null>(null);
  const [course, setCourse] = useState<Course | null>(null);
  const privateCompanion = workbenchVideo && course?.is_workbench_companion === true;
  const appliedPosition = useRef('');
  const previousFavorite = useRef({ id, isFavorite });
  const [favoriteFeedback, setFavoriteFeedback] = useState<'added' | 'removed'>();
  useEffect(() => {
    const previous = previousFavorite.current;
    previousFavorite.current = { id, isFavorite };
    if (previous.id !== id || previous.isFavorite === isFavorite) {
      setFavoriteFeedback(undefined);
      return;
    }
    setFavoriteFeedback(isFavorite ? 'added' : 'removed');
    const timer = window.setTimeout(() => setFavoriteFeedback(undefined), 280);
    return () => window.clearTimeout(timer);
  }, [id, isFavorite]);
  const renewedPlayback = useRef<{ time: number; playing: boolean } | null>(null);
  const media = useProtectedMedia(course?.video_file, () => {
    const video = videoRef.current;
    if (video?.readyState) renewedPlayback.current = { time: video.currentTime, playing: !video.paused };
  });
  const poster = useProtectedMedia(course?.cover_image);
  const renewVideoTicket = async () => {
    const video = videoRef.current;
    if (!video || !media.crossOrigin || renewedPlayback.current) return;
    renewedPlayback.current = { time: video.currentTime, playing: !video.paused };
    const result = await media.refresh();
    if (result.isError) { renewedPlayback.current = null; toast.error(t('视频授权更新失败，请重新打开课程')); }
  };
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [completionSaved, setCompletionSaved] = useState(false);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const { videoSpeed: playbackRate, videoSubtitles, setExperience } = useSystemStore();
  const [linkedSubtitles, setLinkedSubtitles] = useState<boolean | null>(null);
  const subtitlesVisible = linkedSeconds === null ? videoSubtitles : linkedSubtitles ?? true;
  const { host: sidebarHost, view: sidebarView, visible: sidebarVisible, setAvailable: setSidebarAvailable } = useContext(CourseSidebarContext);
  const { open: openProjectChat } = useContext(ProjectChatSidebarContext);
  const [showControls, setShowControls] = useState(true);
  const [isMuted, setIsMuted] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [videoAspectRatio, setVideoAspectRatio] = useState(16 / 9);
  const hideControlsTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const courseId = Number(id);
  const offlineDownload = desktopState?.downloads.find(item => item.courseId === courseId);
  const [offlineNow, setOfflineNow] = useState(Date.now);
  useEffect(() => {
    if (!offlineDownload?.expiresAt) return;
    const timer = window.setInterval(() => setOfflineNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [offlineDownload?.expiresAt]);
  const offlineReady = offlineDownload?.status === 'ready'
    && (!offlineDownload.expiresAt || offlineDownload.expiresAt > offlineNow);
  const [offlinePending, setOfflinePending] = useState(false);

  const handleOffline = async () => {
    const desktop = window.unimindDesktop;
    if (!desktop) return;
    setOfflinePending(true);
    try {
      if (offlineReady) await desktop.openOfflineCourse(courseId);
      else useDesktopStore.setState({ state: await desktop.downloadCourse(courseId) });
    } catch (error) {
      toast.error(error instanceof Error ? error.message : t('离线课程操作失败，请重试。'));
    } finally {
      setOfflinePending(false);
    }
  };

  useNotesSidebarAvailability(!loading && course?.id === courseId);
  const sidebarReady = !loading && course?.id === courseId;
  useEffect(() => {
    setSidebarAvailable(!isPhone && sidebarReady);
    return () => setSidebarAvailable(false);
  }, [isPhone, sidebarReady, courseId, setSidebarAvailable]);
  useEffect(() => {
    if (projectId && sidebarReady && !window.matchMedia('(max-width: 767px)').matches) openProjectChat();
  }, [projectId, sidebarReady, openProjectChat]);
  useLearningSession({ enabled: !privateCompanion && !loading && course?.id === courseId && !!course.video_file, kind: 'video', courseId, videoRef });

  useEffect(() => {
    const video = videoRef.current;
    if (privateCompanion || !video || !course?.video_file) return;
    let lastTick = performance.now();
    let watched = 0;
    let saving = false;
    const pending: { position: number; duration: number; watched_seconds: number; event_id: string }[] = [];
    const tick = () => {
      const now = performance.now();
      const delta = (now - lastTick) / 1000;
      if (!video.paused && !video.seeking && !video.ended && video.readyState >= 2 && delta <= 5) watched += delta;
      lastTick = now;
    };
    const flush = async () => {
      tick();
      if (watched > 0) {
        pending.push({ position: video.currentTime, duration: Number.isFinite(video.duration) ? video.duration : 0, watched_seconds: Math.min(120, watched), event_id: crypto.randomUUID() });
        watched = 0;
      }
      if (saving) return;
      saving = true;
      try { while (pending.length) { await api.post(`/courses/${courseId}/progress/`, pending[0]); pending.shift(); } }
      catch { /* Keep the same event ID for the next retry. */ }
      finally { saving = false; }
    };
    const syncPosition = () => { lastTick = performance.now(); };
    const onPause = () => { void flush(); };
    video.addEventListener('play', syncPosition);
    video.addEventListener('seeking', syncPosition);
    video.addEventListener('pause', onPause);
    const clock = window.setInterval(tick, 1000);
    const save = window.setInterval(() => { void flush(); }, 10000);
    return () => { clearInterval(clock); clearInterval(save); video.removeEventListener('play', syncPosition); video.removeEventListener('seeking', syncPosition); video.removeEventListener('pause', onPause); void flush(); };
  }, [courseId, course?.video_file, loading, privateCompanion]);

  const SPEEDS = [1, 1.25, 1.5, 2];

  useEffect(() => {
    const onFSChange = () => {
      const isFS = !!document.fullscreenElement;
      setIsFullscreen(isFS);
      // 退出全屏时解锁方向（进入时的 lock 在 toggleFullscreen 手势上下文里调用）
      if (!isFS) {
        try { screen.orientation?.unlock?.(); } catch { /* Orientation locking is optional; fullscreen remains available. */ }
      }
    };
    // iOS Safari webkit 全屏事件（原生播放器自动处理横屏）
    const onWebkitFSEnter = () => setIsFullscreen(true);
    const onWebkitFSExit = () => setIsFullscreen(false);
    document.addEventListener('fullscreenchange', onFSChange);
    document.addEventListener('webkitbeginfullscreen', onWebkitFSEnter);
    document.addEventListener('webkitendfullscreen', onWebkitFSExit);
    return () => {
      document.removeEventListener('fullscreenchange', onFSChange);
      document.removeEventListener('webkitbeginfullscreen', onWebkitFSEnter);
      document.removeEventListener('webkitendfullscreen', onWebkitFSExit);
    };
  }, []);

  const scheduleHideControls = () => {
    if (hideControlsTimer.current) clearTimeout(hideControlsTimer.current);
    hideControlsTimer.current = setTimeout(() => setShowControls(false), 3000);
  };

  const handleVideoInteraction = () => {
    setShowControls(true);
    scheduleHideControls();
  };

  const toggleFullscreen = async () => {
    const v = videoRef.current as (HTMLVideoElement & { webkitDisplayingFullscreen?: boolean; webkitExitFullscreen?: () => void; webkitEnterFullscreen?: () => void }) | null;
    // 退出全屏（标准全屏或 iOS Safari webkit 全屏）
    if (document.fullscreenElement || v?.webkitDisplayingFullscreen) {
      document.exitFullscreen().catch(() => {});
      v?.webkitExitFullscreen?.();
      return;
    }
    if (!v) return;
    // iOS Safari：使用原生播放器全屏，自动处理横屏
    if (v.webkitEnterFullscreen) {
      v.webkitEnterFullscreen();
      return;
    }
    // 标准浏览器：全屏容器 div 使视频可自由撑满
    const container = videoContainerRef.current;
    if (!container) return;
    flushSync(() => setIsFullscreen(true));
    try {
      await container.requestFullscreen();
      // 紧跟在 requestFullscreen 后锁横屏，必须在此处（用户手势上下文中）调用
      try { await (screen.orientation as ScreenOrientation & { lock?: (orientation: string) => Promise<void> })?.lock?.('landscape'); } catch { /* Orientation locking is optional; fullscreen remains available. */ }
    } catch {
      setIsFullscreen(false);
    }
  };

  const toggleMute = () => {
    const v = videoRef.current;
    if (!v) return;
    v.muted = !v.muted;
    setIsMuted(v.muted);
  };

  const cycleSpeed = () => {
    const v = videoRef.current;
    if (!v) return;
    const idx = SPEEDS.indexOf(playbackRate);
    const next = SPEEDS[(idx + 1) % SPEEDS.length];
    v.playbackRate = next;
    setExperience({ videoSpeed: next as ExperiencePreferences['videoSpeed'] });
  };

  // 同步 video 初始状态
  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    setIsMuted(v.muted);
    v.playbackRate = playbackRate;
  }, [course?.video_file, loading, playbackRate]);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (!shouldTogglePlayback(event)) return;
      const video = videoRef.current;
      if (!video) return;
      event.preventDefault();
      if (video.paused) void video.play(); else video.pause();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const fetchData = async () => {
      try {
        setLoading(true);
        setCourse(null);
        setNotFound(false);
        setCompletionSaved(false);
        setVideoAspectRatio(16 / 9);
        const res = await api.get<Course>(`/courses/${courseId}/`, {
          signal: controller.signal,
          params: workbenchProject === null ? undefined : { workbench_project: workbenchProject },
        });
        if (controller.signal.aborted) return;
        if (personal && res.data.is_workbench_companion && workbenchProject === null) setNotFound(true);
        else setCourse(res.data);
      } catch (e) {
        if (!controller.signal.aborted) {
          if (personal && isAxiosError(e) && [403, 404].includes(e.response?.status ?? 0)) setNotFound(true);
          else console.error('fetchCourse failed', e);
        }
      }
      finally { if (!controller.signal.aborted) setLoading(false); }
    };
    fetchData();
    return () => controller.abort();
  }, [courseId, workbenchProject, personal]);

  const handleVideoEnd = async () => {
    if (privateCompanion || completionSaved) return;
    try {
      await api.post(`/courses/${courseId}/progress/`, { is_finished: true });
      setCompletionSaved(true);
      toast.success(t('已看完'));
    } catch (e) {
      console.error("Failed to save course completion", e);
    }
  };

  const handleTimeUpdate = (e: React.SyntheticEvent<HTMLVideoElement>) => {
    setCurrentTime(e.currentTarget.currentTime);
  };

  const handleVideoResize = (e: React.SyntheticEvent<HTMLVideoElement>) => {
    const { videoWidth, videoHeight } = e.currentTarget;
    if (videoWidth > 0 && videoHeight > 0) setVideoAspectRatio(videoWidth / videoHeight);
  };

  const seekTo = useCallback((seconds: number) => {
    if (!videoRef.current) return;
    videoRef.current.currentTime = seconds;
    setCurrentTime(seconds);
  }, []);

  const applyLinkedPosition = useCallback((video: HTMLVideoElement) => {
    if (linkedSeconds === null) return false;
    if (personal) {
      if (appliedPosition.current === locationKey) return false;
      appliedPosition.current = locationKey;
      seekTo(Number.isFinite(video.duration) ? Math.min(linkedSeconds, video.duration) : linkedSeconds);
    } else {
      if (!(linkedSeconds < video.duration)) return false;
      seekTo(linkedSeconds);
    }
    return true;
  }, [linkedSeconds, locationKey, personal, seekTo]);

  useEffect(() => {
    const video = videoRef.current;
    if (video?.readyState && (!personal || !renewedPlayback.current)) applyLinkedPosition(video);
  }, [applyLinkedPosition, personal]);

  const handleLoadedMetadata = (e: React.SyntheticEvent<HTMLVideoElement>) => {
    const video = e.currentTarget;
    handleVideoResize(e);
    video.playbackRate = playbackRate;
    const dur = video.duration || 0;
    setDuration(dur);
    const restored = renewedPlayback.current;
    if (restored) {
      renewedPlayback.current = null;
      if (!personal || !applyLinkedPosition(video)) seekTo(restored.time);
      if (restored.playing) void video.play().catch(() => toast(t('点击播放继续观看')));
      return;
    }
    if (!privateCompanion && Number.isFinite(dur) && dur > 0) api.post(`/courses/${courseId}/progress/`, { duration: dur }).catch(() => {});
    if (applyLinkedPosition(video) || (personal && linkedSeconds !== null)) return;
    // 续播：从上次位置继续（已完成、接近开头或结尾则不跳）
    const p = course?.progress;
    if (p && !p.is_finished && p.last_position > 10 && dur > 0 && p.last_position < dur - 10) {
      video.currentTime = p.last_position;
      setCurrentTime(p.last_position);
      toast.info(t('已从上次位置继续播放'));
    }
  };

  const handleSeek = (e: React.ChangeEvent<HTMLInputElement>) => {
    const v = videoRef.current;
    if (!v || !duration) return;
    const t = Number(e.target.value);
    v.currentTime = t;
    setCurrentTime(t);
  };

  const workbenchToolbar = personal && (course || projectId) && <CourseWorkbenchToolbar
    courseId={courseId} title={course?.title ?? ''} projectId={projectId}
    linkedConversation={linkedConversation} canImport={!!course && !privateCompanion} />;

  if (loading) return <>
    {workbenchToolbar}
    <div className="um-lesson um-lesson-state" role="status">
      <div className="h-10 w-10 border-4 border-border border-t-primary rounded-full animate-spin" />
      <p>{t('正在加载课程…')}</p>
    </div>
  </>;

  if (!course) return notFound && missingCourse ? missingCourse : <>
    {workbenchToolbar}
    <div className="um-lesson um-lesson-state">{t('课程未找到')}</div>
  </>;

  return (
    <div className="um-lesson um-lesson-unified"
      data-personal-course={personal || undefined} style={{ '--um-video-aspect-ratio': videoAspectRatio } as React.CSSProperties}>
      {workbenchToolbar}
      <section className="um-lesson-view" aria-label={t('视频与课程信息')}>
        <div className="um-lesson-stage">
        <div
          ref={videoContainerRef}
          className="um-lesson-player"
          data-fullscreen={isFullscreen || undefined}
          onMouseMove={handleVideoInteraction}
          onMouseLeave={() => setShowControls(false)}
          onTouchStart={handleVideoInteraction}
        >
          {course.video_file ? (
            <>
            <video
              ref={videoRef}
              crossOrigin="anonymous"
              playsInline
              onEnded={handleVideoEnd}
              onTimeUpdate={handleTimeUpdate}
              onSeeked={handleTimeUpdate}
              onLoadedMetadata={handleLoadedMetadata}
              onResize={handleVideoResize}
              onPlay={() => { setIsPlaying(true); scheduleHideControls(); }}
              onPause={() => {
                if (renewedPlayback.current) return;
                setIsPlaying(false);
                setShowControls(true);
                // 暂停时补存进度，避免最后 10 秒内的位置丢失
                if (!privateCompanion) api.post(`/courses/${courseId}/progress/`, { position: videoRef.current?.currentTime ?? 0 }).catch(() => {});
              }}
              onClick={() => { if (videoRef.current?.paused) void videoRef.current.play(); else videoRef.current?.pause(); }}
              src={media.src || undefined}
              onError={() => void renewVideoTicket()}
              className="um-lesson-video"
              preload="metadata"
              poster={poster.src || undefined}
            />
            <SubtitlesOverlay courseId={courseId} currentTime={currentTime} visible={subtitlesVisible} />
            <div className="um-lesson-controls" data-visible={showControls || !isPlaying || undefined}>
              <input className="um-lesson-progress" type="range" min="0" max={duration || 0} step="0.1" value={Math.min(currentTime, duration)} onChange={handleSeek} disabled={!duration} aria-label={t('播放进度')} aria-valuetext={`${formatTime(currentTime)} / ${formatTime(duration)}`} />
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium text-white/70 tabular-nums">{formatTime(currentTime)} / {formatTime(duration)}</span>
                <div className="flex items-center gap-0.5">
                  <button
                    onClick={() => { if (videoRef.current?.paused) void videoRef.current.play(); else videoRef.current?.pause(); }}
                    className="rounded-md p-1.5 text-white/70 hover:text-white transition-colors"
                    aria-label={isPlaying ? t('暂停') : t('播放')}
                    title={isPlaying ? t('暂停') : t('播放')}
                  >
                    {isPlaying ? <Pause className="h-[18px] w-[18px]" /> : <Play className="h-[18px] w-[18px]" />}
                  </button>
                  <button onClick={toggleMute} className="rounded-md p-1.5 text-white/70 hover:text-white transition-colors" aria-label={isMuted ? t('取消静音') : t('静音')} title={isMuted ? t('取消静音') : t('静音')}>
                    {isMuted ? <SpeakerX className="h-[18px] w-[18px]" /> : <SpeakerHigh className="h-[18px] w-[18px]" />}
                  </button>
                  <button onClick={cycleSpeed} className="rounded-md px-1.5 py-1 text-xs font-bold text-white/70 hover:text-white transition-colors min-w-[32px] text-center" aria-label={t('播放速度')} title={t('播放速度')}>
                    {playbackRate}x
                  </button>
                  <button onClick={() => {
                    if (linkedSeconds !== null) setLinkedSubtitles(!subtitlesVisible);
                    else setExperience({ videoSubtitles: !subtitlesVisible });
                  }} className={`rounded-md p-1.5 transition-colors ${subtitlesVisible ? 'bg-white/20 text-white' : 'text-white/70 hover:text-white'}`} aria-label={subtitlesVisible ? t('关闭字幕') : t('开启字幕')} title={subtitlesVisible ? t('关闭字幕') : t('开启字幕')}>
                    <ClosedCaptioning className="h-[18px] w-[18px]" />
                  </button>
                  <button onClick={toggleFullscreen} className="rounded-md p-1.5 text-white/70 hover:text-white transition-colors" aria-label={isFullscreen ? t('退出全屏') : t('全屏')} title={isFullscreen ? t('退出全屏') : t('全屏')}>
                    {isFullscreen ? <ArrowsIn className="h-[18px] w-[18px]" /> : <ArrowsOut className="h-[18px] w-[18px]" />}
                  </button>
                </div>
              </div>
            </div>
            </>
          ) : (
            <div className="um-lesson-no-video"><Play size={32} weight="light" /><p>{t('暂无视频')}</p></div>
          )}
        </div>
        </div>
        <header className="um-lesson-heading">
          <div>{!privateCompanion && <p className="um-lesson-module">{[course.subject_name, course.module_name].filter(Boolean).join(' / ') || t('待归类')}</p>}<h1>{course.title}</h1></div>
          {!personal && <div className="flex flex-wrap items-center justify-end gap-2">
            {window.unimindDesktop && course.video_file && (
              <button className="um-lesson-favorite" disabled={offlinePending || offlineDownload?.status === 'downloading'} onClick={() => void handleOffline()} title={offlineDownload?.error}>
                {offlineReady ? <Play size={18} /> : <Download size={18} />}
                {offlineDownload?.status === 'downloading'
                  ? t('下载中{0}', { 0: offlineDownload.totalBytes > 0 ? ` ${Math.min(100, Math.floor(offlineDownload.receivedBytes / offlineDownload.totalBytes * 100))}%` : '…' })
                  : offlineReady ? t('离线播放') : offlineDownload?.status === 'paused' ? t('继续下载') : offlineDownload?.status === 'failed' ? t('重试下载') : offlineDownload ? t('重新下载') : t('下载课程')}
              </button>
            )}
            {offlineDownload?.status === 'downloading' && window.unimindDesktop?.pauseDownload && <button className="um-lesson-favorite" disabled={offlinePending} onClick={async () => {
              setOfflinePending(true);
              try { useDesktopStore.setState({ state: await window.unimindDesktop!.pauseDownload!(courseId) }); }
              catch (error) { toast.error(error instanceof Error ? error.message : t('暂停失败，请重试。')); }
              finally { setOfflinePending(false); }
            }}><Pause size={18} />{t('暂停下载')}</button>}
            <button className="um-lesson-favorite" disabled={favoritePending || !onFavoriteChange} onClick={onFavoriteChange} aria-pressed={isFavorite}><Star size={18} weight={isFavorite ? 'fill' : 'regular'} data-favorite-feedback={favoriteFeedback} />{hasCourseCatalog ? (isFavorite ? t('已收藏') : t('收藏')) : (isFavorite ? t('已保存') : t('保存课程'))}</button>
          </div>}
        </header>
        {isPhone ? (
          <div className="um-lesson-phone-panels">
            <div className="um-lesson-phone-tabs" role="tablist" aria-label={t('课程内容')}>
              <SegmentedHighlight />
              {([
                ...(!privateCompanion ? [['intro', t('课程简介')] as const] : []),
                ['outline', t('课程大纲')] as const,
                ['materials', t('资料')] as const,
                ['chat', t('小宇')] as const,
              ]).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={(privateCompanion && mobileTab === 'intro' ? 'outline' : mobileTab) === key}
                  data-segment-selected={(privateCompanion && mobileTab === 'intro' ? 'outline' : mobileTab) === key || undefined}
                  onClick={() => setMobileTab(key)}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="um-lesson-phone-body">
              {!privateCompanion && mobileTab === 'intro' && (
                <section className="um-lesson-intro" aria-label={t('课程简介')}>
                  <div className="um-lesson-description"><p>{course.description || t('暂无课程简介')}</p></div>
                </section>
              )}
              {(mobileTab === 'outline' || (privateCompanion && mobileTab === 'intro')) && (
                <section className="um-lesson-outline-section" aria-label={t('课程大纲')}>
                  {course.ai_outline_enabled !== false || (personal && linkedSeconds !== null)
                    ? <OutlinePanel courseId={courseId} videoRef={videoRef} enabled={course.ai_outline_enabled !== false}
                        currentTime={personal && linkedSeconds !== null ? currentTime : undefined} />
                    : <p className="um-lesson-empty">{t('本课程暂无大纲')}</p>}
                </section>
              )}
              {mobileTab === 'materials' && (
                <section className="um-lesson-resources" aria-label={t('课程资料')}>
                  {course.courseware && <ProtectedMediaLink href={course.courseware} download target="_blank" rel="noopener noreferrer"><FileText size={17} /><span>{t('教学课件')}</span><Download size={15} /></ProtectedMediaLink>}
                  {course.reference_materials && <ProtectedMediaLink href={course.reference_materials} download target="_blank" rel="noopener noreferrer"><FileText size={17} /><span>{t('参考资料')}</span><Download size={15} /></ProtectedMediaLink>}
                  {!course.courseware && !course.reference_materials && <p className="um-lesson-empty">{t('暂无课程资料')}</p>}
                </section>
              )}
              {mobileTab === 'chat' && (
                <div className="um-lesson-phone-chat">
                  {projectId ? <ProjectCourseChat key={`${projectId}:${linkedConversation || ''}`} projectId={projectId} linkedConversation={linkedConversation}
                    courseId={courseId} videoRef={videoRef} mode="sidebar" visible={mobileTab === 'chat'} onSeek={seekTo} workbench={personal} />
                    : <CourseChatPanel key={`${userId}:${courseId}`} courseId={courseId} videoRef={videoRef}
                      mode="sidebar" visible={mobileTab === 'chat'} onSeek={seekTo} />}
                </div>
              )}
            </div>
          </div>
        ) : (
          !privateCompanion && <section className="um-lesson-intro" aria-labelledby="lesson-intro-heading">
            <h2 id="lesson-intro-heading">{t('课程简介')}</h2>
            <div className="um-lesson-description"><p>{course.description || t('暂无课程简介')}</p></div>
          </section>
        )}
      </section>
      {!isPhone && sidebarReady && sidebarHost && createPortal(<aside className="um-course-sidebar-content" aria-label={t('课程侧栏')}>
        <div id="sidebar-panel-chat" role="tabpanel" aria-labelledby="sidebar-tab-chat" className="um-course-sidebar-chat" hidden={sidebarView !== 'chat'}>
          {projectId ? <ProjectCourseChat key={`${projectId}:${linkedConversation || ''}`} projectId={projectId} linkedConversation={linkedConversation}
            courseId={courseId} videoRef={videoRef} mode="sidebar" visible={sidebarVisible && sidebarView === 'chat'} onSeek={seekTo} workbench={personal} />
            : <CourseChatPanel key={`${userId}:${courseId}`} courseId={courseId} videoRef={videoRef}
              mode="sidebar" visible={sidebarVisible && sidebarView === 'chat'} onSeek={seekTo} />}
        </div>
        <div id="sidebar-panel-outline" role="tabpanel" aria-labelledby="sidebar-tab-outline" className="um-course-info" hidden={sidebarView !== 'outline'}>
        <section className="um-lesson-outline-section" aria-labelledby="lesson-outline-heading">
          <h2 id="lesson-outline-heading">{t('课程大纲')}</h2>
          {course.ai_outline_enabled !== false || (personal && linkedSeconds !== null)
            ? <OutlinePanel courseId={courseId} videoRef={videoRef} enabled={course.ai_outline_enabled !== false}
              currentTime={personal && linkedSeconds !== null ? currentTime : undefined}
              visible={sidebarVisible && sidebarView === 'outline'} onSeek={personal ? seekTo : undefined} />
            : <p className="um-lesson-empty">{t('本课程暂无大纲')}</p>}
        </section>
        </div>
        <div id="sidebar-panel-materials" role="tabpanel" aria-labelledby="sidebar-tab-materials" className="um-course-info" hidden={sidebarView !== 'materials'}>
        <section className="um-lesson-resources" aria-labelledby="lesson-resources-heading">
          <h2 id="lesson-resources-heading">{t('课程资料')}</h2>
          {course.courseware && <ProtectedMediaLink href={course.courseware} download target="_blank" rel="noopener noreferrer"><FileText size={18} /><span>{t('教学课件')}</span><Download size={16} /></ProtectedMediaLink>}
          {course.reference_materials && <ProtectedMediaLink href={course.reference_materials} download target="_blank" rel="noopener noreferrer"><FileText size={18} /><span>{t('参考资料')}</span><Download size={16} /></ProtectedMediaLink>}
          {!course.courseware && !course.reference_materials && <p className="um-lesson-empty">{t('暂无课程资料')}</p>}
        </section>
        </div>
      </aside>, sidebarHost)}
    </div>
  );
};
