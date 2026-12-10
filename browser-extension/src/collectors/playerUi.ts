import type { VideoPlatform } from '../shared/types';

type PlayerPlatform = Extract<VideoPlatform, 'bilibili' | 'youtube'>;
type MarkKind = 'conquered' | 'bookmark';

const PLAYERS = {
  bilibili: '#bilibili-player, #bilibiliPlayer, .bpx-player, .bpx-player-container',
  youtube: '#movie_player, ytd-reel-video-renderer[is-active]',
};

const TITLES = {
  bilibili: 'h1.video-title, .video-info h1, #viewbox_report h1, [class*="mediainfo_mediaTitle"]',
  youtube: 'ytd-watch-metadata h1, #above-the-fold #title h1, ytd-reel-video-renderer[is-active] h2',
};

const TIMELINES = {
  bilibili: ['.bpx-player-progress-wrap', '.bpx-player-progress'],
  youtube: ['.ytp-progress-bar-container', '.ytp-progress-bar'],
} as const;
const ACTIVE_SHORT = 'ytd-reel-video-renderer[is-active]';
const SHORTS_TIMELINE = 'desktop-shorts-player-controls #progress-bar';

const PAUSE_NOTICE_MS = 3500;
const OVERLAY_STYLES = `
  :host {
    all: initial !important;
    display: block !important;
    position: absolute !important;
    pointer-events: none !important;
    z-index: 12 !important;
  }
  :host([data-unimind-rescue-toast]) {
    top: 14px !important;
    right: 14px !important;
    max-width: calc(100% - 28px) !important;
  }
  :host([data-unimind-rescue-timeline]) { inset: 0 !important; }
  .pause-notice, .timeline-tooltip {
    box-sizing: border-box;
    color: #fff;
    box-shadow: 0 3px 12px #0005;
    font: 600 12px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
  }
  .pause-notice {
    display: block;
    padding: 6px 11px;
    border-radius: 999px;
    background: #4338ca;
  }
  .pin {
    position: absolute;
    top: 50%;
    width: 8px;
    height: 8px;
    box-sizing: border-box;
    border: 1px solid #fff;
    border-radius: 50%;
    background: #10b981;
    box-shadow: 0 0 5px #059669aa;
    transform: translate(-50%, -50%);
  }
  .pin.bookmark { background: #60a5fa; box-shadow: 0 0 5px #2563ebaa; }
  .timeline-tooltip {
    position: absolute;
    bottom: calc(100% + 6px);
    width: max-content;
    max-width: min(240px, 100%);
    padding: 4px 7px;
    border-radius: 6px;
    background: #17222bf2;
    overflow-wrap: anywhere;
    transform: translateX(-50%);
  }
`;

const BUTTON_STYLES = `
  :host {
    all: initial !important;
    display: inline-flex !important;
    vertical-align: middle !important;
    align-self: center !important;
    flex: 0 0 auto !important;
    margin: 0 4px !important;
    --um-color-surface: #ffffff;
    --um-color-text: #202226;
    --um-color-border: #e2e5e9;
    --um-color-hover: #eef0f3;
    --um-color-accent: #4f5fa6;
  }
  button {
    all: unset;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    box-sizing: border-box;
    min-height: 28px;
    padding: 4px 10px;
    border: 1px solid var(--um-color-border);
    border-radius: 999px;
    background: var(--um-color-surface);
    color: var(--um-color-text);
    font: 500 12px/18px -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
    white-space: nowrap;
    cursor: pointer;
    transition: background-color 150ms ease, border-color 150ms ease;
  }
  .brand-dot { width: 6px; height: 6px; flex: 0 0 auto; border-radius: 50%; background: var(--um-color-accent); }
  button:hover { background: var(--um-color-hover); }
  button:active { border-color: var(--um-color-accent); }
  button:focus-visible { outline: 2px solid var(--um-color-accent); outline-offset: 2px; }
  @media (prefers-color-scheme: dark) {
    :host {
      --um-color-surface: #202227;
      --um-color-text: #eceef2;
      --um-color-border: #343840;
      --um-color-hover: #2a2e35;
      --um-color-accent: #a8b6f0;
    }
  }
  @media (prefers-reduced-motion: reduce) { button { transition: none; } }
`;

export function findPlayerVideo(platform: PlayerPlatform): HTMLVideoElement | null {
  const fullscreen = document.fullscreenElement;
  if (fullscreen instanceof HTMLVideoElement) return fullscreen;
  const fullscreenVideo = fullscreen?.querySelector('video');
  if (fullscreenVideo) return fullscreenVideo;

  if (platform === 'youtube') {
    const activeShort = document.querySelector<HTMLVideoElement>(`${ACTIVE_SHORT} video`);
    if (activeShort && location.pathname.startsWith('/shorts/')) return activeShort;
    const main = document.querySelector<HTMLVideoElement>('#movie_player video.html5-main-video');
    if (main) return main;
  }

  const playerVideo = document.querySelector<HTMLVideoElement>(`:is(${PLAYERS[platform]}) video`);
  return playerVideo ?? document.querySelector('video');
}

export function readPlayerTitle(platform: PlayerPlatform): string {
  return document.querySelector(TITLES[platform])?.textContent?.trim() ||
    document.title.replace(/\s*[-–—|_]\s*(?:YouTube|哔哩哔哩.*)$/iu, '').trim();
}

function createOverlay(kind: 'toast' | 'timeline') {
  const host = document.createElement('span');
  host.setAttribute(`data-unimind-rescue-${kind}`, '');
  const root = host.attachShadow({ mode: 'open' });
  const style = document.createElement('style');
  style.textContent = OVERLAY_STYLES;
  root.append(style);
  return { host, root };
}

function mountOverlay(anchor: HTMLElement, host: HTMLSpanElement): () => void {
  const position = anchor.style.getPropertyValue('position');
  const priority = anchor.style.getPropertyPriority('position');
  const needsPosition = getComputedStyle(anchor).position === 'static';
  if (needsPosition) anchor.style.setProperty('position', 'relative');
  anchor.append(host);
  return () => {
    host.remove();
    if (needsPosition && anchor.style.position === 'relative') {
      anchor.style.setProperty('position', position, priority);
    }
  };
}

function formatPinTime(seconds: number): string {
  const whole = Math.floor(seconds);
  const minutes = Math.floor(whole / 60);
  const remainder = String(whole % 60).padStart(2, '0');
  return minutes < 60
    ? `${String(minutes).padStart(2, '0')}:${remainder}`
    : `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}:${remainder}`;
}

export function createVideoRescuePlayerUi(platform: PlayerPlatform) {
  const [progressContainer, progressBar] = TIMELINES[platform];
  const toast = createOverlay('toast');
  const notice = document.createElement('span');
  notice.className = 'pause-notice';
  notice.setAttribute('role', 'status');
  notice.textContent = '⏸ 小宇已为你暂停视频，拆解完继续播';
  toast.root.append(notice);

  const timeline = createOverlay('timeline');
  const tooltip = document.createElement('span');
  tooltip.className = 'timeline-tooltip';
  tooltip.setAttribute('role', 'tooltip');
  tooltip.hidden = true;
  timeline.root.append(tooltip);

  const marks = new Map<number, { seconds: number; kind: MarkKind; pin: HTMLSpanElement }>();
  let activeKey: string | null = null;
  let activeVideo: HTMLVideoElement | null = null;
  let pauseTimer: number | undefined;
  let removeToast: (() => void) | undefined;
  let track: HTMLElement | null = null;
  let removeTimeline: (() => void) | undefined;
  let renderedDuration: number | undefined;
  let hoveredPin: HTMLSpanElement | undefined;

  function hideTooltip() {
    hoveredPin = undefined;
    tooltip.hidden = true;
  }

  function showHoveredMark(event: PointerEvent) {
    if (!track) return;
    const bounds = track.getBoundingClientRect();
    if (bounds.width <= 0) return;
    const x = event.clientX - bounds.left;
    let distance = 7;
    let nearest: typeof hoveredPin;
    let center = 0;
    for (const { pin } of marks.values()) {
      const pinCenter = Number.parseFloat(pin.style.left) * bounds.width / 100;
      const offset = Math.abs(pinCenter - x);
      if (offset < distance) {
        distance = offset;
        nearest = pin;
        center = pinCenter;
      }
    }
    if (nearest === hoveredPin) return;
    if (!nearest) return hideTooltip();
    hoveredPin = nearest;
    tooltip.textContent = nearest.title;
    tooltip.hidden = false;
    const margin = tooltip.offsetWidth / 2;
    tooltip.style.left = `${Math.max(margin, Math.min(center, bounds.width - margin))}px`;
  }

  function hidePaused() {
    window.clearTimeout(pauseTimer);
    pauseTimer = undefined;
    removeToast?.();
    removeToast = undefined;
  }

  function detachTimeline() {
    track?.removeEventListener('pointermove', showHoveredMark, true);
    track?.removeEventListener('pointerleave', hideTooltip);
    removeTimeline?.();
    removeTimeline = undefined;
    track = null;
    hideTooltip();
  }

  function mount() {
    const player = activeVideo?.closest<HTMLElement>(PLAYERS[platform]) ?? null;
    if (pauseTimer !== undefined && toast.host.parentElement !== player) {
      removeToast?.();
      removeToast = player ? mountOverlay(player, toast.host) : undefined;
    }

    const duration = activeVideo?.duration ?? 0;
    const short = platform === 'youtube' ? activeVideo?.closest(ACTIVE_SHORT) : null;
    const nextTrack = player && marks.size && Number.isFinite(duration) && duration > 0
      ? short?.querySelector<HTMLElement>(SHORTS_TIMELINE) ??
        player.querySelector<HTMLElement>(progressContainer) ?? player.querySelector<HTMLElement>(progressBar)
      : null;
    if (nextTrack !== track || (nextTrack && timeline.host.parentElement !== nextTrack)) {
      detachTimeline();
      track = nextTrack;
      if (track) {
        removeTimeline = mountOverlay(track, timeline.host);
        track.addEventListener('pointermove', showHoveredMark, { capture: true, passive: true });
        track.addEventListener('pointerleave', hideTooltip, { passive: true });
      }
    }
    if (track && renderedDuration !== duration) {
      for (const { seconds, pin } of marks.values()) {
        pin.style.left = `${Math.min(1, seconds / duration) * 100}%`;
      }
      renderedDuration = duration;
    }
  }

  return {
    sync(videoKey: string | null, video: HTMLVideoElement | null) {
      if (activeKey !== videoKey) {
        hidePaused();
        detachTimeline();
        for (const mark of marks.values()) mark.pin.remove();
        marks.clear();
        renderedDuration = undefined;
      }
      activeKey = videoKey;
      activeVideo = video;
      mount();
    },
    showPaused() {
      window.clearTimeout(pauseTimer);
      pauseTimer = window.setTimeout(hidePaused, PAUSE_NOTICE_MS);
      mount();
    },
    hidePaused,
    mark(seconds: number, conceptTitle: string, kind: MarkKind = 'conquered') {
      // A manual bookmark at this moment can become a conquered point without two overlapping dots.
      const key = Math.floor(seconds);
      const existing = marks.get(key);
      if (existing && kind === 'bookmark') return;
      hideTooltip();
      const pin = existing?.pin ?? document.createElement('span');
      pin.className = kind === 'bookmark' ? 'pin bookmark' : 'pin';
      pin.title = kind === 'bookmark' ? `📌 已标记 ${formatPinTime(seconds)}` : `✓ 已攻克 ${formatPinTime(seconds)} · ${conceptTitle}`;
      pin.setAttribute('role', 'img');
      pin.setAttribute('aria-label', pin.title);
      marks.set(key, { seconds, kind, pin });
      timeline.root.append(pin);
      renderedDuration = undefined;
      mount();
    },
    conqueredCount() {
      return Array.from(marks.values()).filter(mark => mark.kind === 'conquered').length;
    },
    dispose() {
      hidePaused();
      detachTimeline();
    },
  };
}

export function observePlayerUi(
  platform: PlayerPlatform,
  isVideoPage: () => boolean,
  openSidePanel: () => void,
): () => void {
  const host = document.createElement('span');
  const root = host.attachShadow({ mode: 'open' });
  const style = document.createElement('style');
  style.textContent = BUTTON_STYLES;
  const button = document.createElement('button');
  button.type = 'button';
  button.title = '打开小宇伴学';
  const dot = document.createElement('span');
  dot.className = 'brand-dot';
  dot.setAttribute('aria-hidden', 'true');
  button.append(dot, document.createTextNode('小宇伴学'));
  button.addEventListener('click', event => {
    event.stopPropagation();
    openSidePanel();
  });
  root.append(style, button);

  function mount() {
    if (!isVideoPage()) {
      host.remove();
      return;
    }
    const player = findPlayerVideo(platform)?.closest(PLAYERS[platform]);
    const controlsSelector = platform === 'bilibili'
      ? '.bpx-player-control-bottom-right'
      : '.ytp-right-controls';
    const controls = player?.querySelector(controlsSelector) ?? document.querySelector(controlsSelector);
    if (controls) {
      if (host.parentElement !== controls) controls.prepend(host);
      return;
    }

    const title = document.querySelector(TITLES[platform]);
    if (!title) host.remove();
    else if (title.nextElementSibling !== host) title.after(host);
  }

  let pendingFrame: number | undefined;
  const scheduleMount = () => {
    if (pendingFrame !== undefined) return;
    pendingFrame = window.requestAnimationFrame(() => {
      pendingFrame = undefined;
      mount();
    });
  };
  const observer = new MutationObserver(scheduleMount);
  observer.observe(document, { childList: true, subtree: true });
  window.addEventListener('popstate', scheduleMount);
  document.addEventListener('yt-navigate-finish', scheduleMount);
  mount();

  return () => {
    observer.disconnect();
    window.removeEventListener('popstate', scheduleMount);
    document.removeEventListener('yt-navigate-finish', scheduleMount);
    if (pendingFrame !== undefined) window.cancelAnimationFrame(pendingFrame);
    host.remove();
  };
}
