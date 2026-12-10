// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createVideoRescuePlayerUi } from '../src/collectors/playerUi';

const TIMELINE = '[data-unimind-rescue-timeline]';
const TOAST = '[data-unimind-rescue-toast]';

const players = [
  { platform: 'bilibili', id: 'bilibili-player', progressClass: 'bpx-player-progress-wrap' },
  { platform: 'youtube', id: 'movie_player', progressClass: 'ytp-progress-bar-container' },
] as const;

function mountPlayer({ id, progressClass }: typeof players[number]) {
  document.body.innerHTML = `<div id="${id}"><video></video><div class="${progressClass}"></div></div>`;
  const video = document.querySelector('video')!;
  Object.defineProperty(video, 'duration', { value: 200 });
  return { video, track: document.querySelector<HTMLElement>(`.${progressClass}`)! };
}

afterEach(() => {
  document.body.replaceChildren();
  vi.useRealTimers();
});

describe('视频救场播放器提示', () => {
  it.each(players)('在 $platform 进度条上标出攻克时间和普通书签，悬停显示说明，切视频后清除', player => {
    const { video, track } = mountPlayer(player);
    const ui = createVideoRescuePlayerUi(player.platform);

    try {
      ui.sync('video-1', video);
      ui.mark(50, '先想再查');
      ui.mark(100, '时间戳', 'bookmark');

      const overlay = track.querySelector<HTMLElement>(TIMELINE)!;
      const conquered = overlay.shadowRoot?.querySelector<HTMLElement>('[aria-label="✓ 已攻克 00:50 · 先想再查"]');
      const bookmark = overlay.shadowRoot?.querySelector<HTMLElement>('[aria-label="📌 已标记 01:40"]');
      expect(conquered?.style.left).toBe('25%');
      expect(bookmark?.style.left).toBe('50%');

      const trackBounds = new DOMRect(30, 0, 200, 8);
      track.getBoundingClientRect = () => trackBounds;
      overlay.getBoundingClientRect = () => trackBounds;
      const tooltip = overlay.shadowRoot?.querySelector<HTMLElement>('[role="tooltip"]');
      const hover = new MouseEvent('pointermove', { clientX: 80, bubbles: true, cancelable: true });
      expect(track.dispatchEvent(hover)).toBe(true);
      expect(tooltip?.hidden).toBe(false);
      expect(tooltip?.textContent).toBe('✓ 已攻克 00:50 · 先想再查');

      track.dispatchEvent(new MouseEvent('pointerleave'));
      expect(tooltip?.hidden).toBe(true);

      ui.sync('video-2', video);

      expect(track.querySelector(TIMELINE)).toBeNull();
    } finally {
      ui.dispose();
    }
  });

  it('同一视频的进度条被播放器重建后恢复原标记', () => {
    const { video, track } = mountPlayer(players[1]);
    const ui = createVideoRescuePlayerUi('youtube');

    try {
      ui.sync('video-1', video);
      ui.mark(50, '先想再查');
      const replacedTrack = document.createElement('div');
      replacedTrack.className = track.className;
      track.replaceWith(replacedTrack);

      ui.sync('video-1', video);

      const restoredPin = replacedTrack.querySelector(TIMELINE)?.shadowRoot
        ?.querySelector<HTMLElement>('[aria-label="✓ 已攻克 00:50 · 先想再查"]');
      expect(restoredPin?.style.left).toBe('25%');
      expect(track.querySelector(TIMELINE)).toBeNull();
    } finally {
      ui.dispose();
    }
  });

  it('暂停提示出现，恢复播放或提示超时后移除', () => {
    vi.useFakeTimers();
    const { video } = mountPlayer(players[0]);
    const ui = createVideoRescuePlayerUi('bilibili');

    try {
      ui.sync('video-1', video);
      ui.showPaused();

      const status = document.querySelector(TOAST)?.shadowRoot?.querySelector('[role="status"]');
      expect(status?.textContent).toBe('⏸ 小宇已为你暂停视频，拆解完继续播');

      ui.hidePaused();
      expect(document.querySelector(TOAST)).toBeNull();

      ui.showPaused();
      vi.advanceTimersByTime(4000);
      expect(document.querySelector(TOAST)).toBeNull();
    } finally {
      ui.dispose();
    }
  });
});
