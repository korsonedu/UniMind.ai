import { useId, useState } from 'react';
import { useVideoRescue, type UseVideoRescueOptions, type VideoRescueState } from '../lib/useVideoRescue';
import type { VideoRescueLesson, VideoRescueOption } from '../lib/videoRescueApi';

function RescueExplanation({ lesson }: { lesson: VideoRescueLesson }) {
  return <section className="video-rescue-stage">
    <p className="video-rescue-stage-label">第 1 幕 · 30 秒大白话拆解（{lesson.range_label}）</p>
    <h3>{lesson.concept_title}</h3>
    <p className="video-rescue-analogy">{lesson.analogy}</p>
    <ol className="video-rescue-flow">
      {lesson.flow_steps.map((step, index) => <li key={index}>{step}</li>)}
    </ol>
  </section>;
}

function RescueQuiz({ lesson, rescue }: { lesson: VideoRescueLesson; rescue: VideoRescueState }) {
  const [answer, setAnswer] = useState<VideoRescueOption | null>(null);
  const questionId = useId();
  const { quick_check: quiz } = lesson;
  const solved = answer?.is_correct === true;

  return <section className="video-rescue-stage">
    <p className="video-rescue-stage-label">第 2 幕 · 5 秒防坑确认</p>
    <h3 id={questionId}>{quiz.question}</h3>
    <div className="video-rescue-options" role="group" aria-labelledby={questionId}>
      {quiz.options.map(option => {
        const selected = option.key === answer?.key;
        const resultClass = selected ? (option.is_correct ? ' is-correct' : ' is-incorrect') : '';
        return <button key={option.key} type="button" className={`video-rescue-option${resultClass}`}
          aria-pressed={selected} aria-disabled={solved} onClick={() => { if (!solved) setAnswer(option); }}>
          <span className="video-rescue-option-key">{option.key}</span>
          <span>{option.text}</span>
        </button>;
      })}
    </div>
    <div className={answer ? `video-rescue-feedback ${solved ? 'is-correct' : 'is-incorrect'}` : 'sr-only'} role="status">
      {answer && <>
        <strong>{solved ? '✓ 这 5 分钟彻底打通！' : '再想一想 · 小宇点拨'}</strong>
        <p>{answer.nudge}</p>
      </>}
    </div>
    {solved && <div className="video-rescue-actions">
      <button type="button" className="video-rescue-primary video-rescue-resume"
        disabled={rescue.resuming || rescue.resumed} onClick={() => void rescue.resume(true)}>
        {rescue.resumed ? '✓ 视频已继续播放' : rescue.resuming ? '正在恢复播放…' : '▶ 听懂了，继续播视频'}
      </button>
      <button type="button" className={`video-rescue-secondary video-rescue-save${rescue.saved ? ' is-saved' : ''}`}
        disabled={rescue.saving || rescue.saved} onClick={() => void rescue.save()}>
        {rescue.saved ? '✅ 已沉淀至 UniMind' : rescue.saving ? '正在沉淀…' : '📌 收入我的 UniMind'}
      </button>
    </div>}
  </section>;
}

export function VideoRescueCard(options: UseVideoRescueOptions) {
  const rescue = useVideoRescue(options);
  const { loading, lesson, positionLabel, rangeLabel, transcriptUnavailable } = rescue;
  const busy = loading || rescue.resuming || rescue.saving || rescue.bookmarking;
  const waitingForPlayer = positionLabel === '--:--';
  const statusClass = waitingForPlayer || transcriptUnavailable ? ' is-unavailable' : '';
  const statusText = transcriptUnavailable ? `暂未读取到字幕 ${positionLabel}` : `字幕同步中 ${positionLabel}`;

  return <section className="video-rescue" aria-label="听懵救场">
    <div className="video-rescue-entry">
      <p className={`video-rescue-status${statusClass}`}>
        <span className="video-rescue-status-dot" aria-hidden="true" />
        {waitingForPlayer ? '正在读取播放时间' : statusText}
      </p>
      <button type="button" className="video-rescue-primary" disabled={busy} onClick={() => void rescue.start('full')}>
        😵 刚才这 5 分钟没听懂，帮我拆开讲
      </button>
      <div className="video-rescue-quick-actions">
        <button type="button" className="video-rescue-secondary" disabled={busy} onClick={() => void rescue.start('quiz_only')}>
          ⚡ 直接考我一道防坑题
        </button>
        <button type="button" className="video-rescue-secondary" disabled={busy} onClick={() => void rescue.bookmark()}>
          {rescue.bookmarking ? '正在标记…' : '📌 仅标记时间戳'}
        </button>
      </div>
    </div>

    {loading && <div className="video-rescue-stage video-rescue-loading" role="status">
      <span className="video-rescue-spinner" aria-hidden="true" />
      <span>{rangeLabel ? `正在抓取 ${rangeLabel} 字幕并拆解为微课…` : '正在读取当前播放时间…'}</span>
    </div>}
    {!loading && lesson && <>
      {rescue.mode === 'full' && <RescueExplanation lesson={lesson} />}
      <RescueQuiz lesson={lesson} rescue={rescue} />
    </>}
    {rescue.error && <p className="video-rescue-error" role="alert">{rescue.error}</p>}
    {rescue.error && rescue.paused && !lesson && <button type="button" className="video-rescue-secondary"
      disabled={rescue.resuming || loading} onClick={() => void rescue.resume(false)}>
      {rescue.resuming ? '正在恢复播放…' : '▶ 继续播放视频'}
    </button>}
    {rescue.notice && <p className="video-rescue-count" role="status">{rescue.notice}</p>}
    {rescue.conqueredCount > 0 && <p className="video-rescue-count">✓ 本次观看已攻克 {rescue.conqueredCount} 个难点</p>}
  </section>;
}
